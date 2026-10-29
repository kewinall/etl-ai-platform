"""Operator-only P3 gate: one real synthetic proposal through a fresh queue DB."""
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from app import queue
from app.access import Actor
from app.ai_gateway import ProposalInput
from app.ai_transport import ModelSocket
from app.contracts import digest
from app.db import connect
from test_auth import admin, auth_env
from test_queue import queue_project

__all__ = ['admin', 'auth_env', 'queue_project']
pytestmark = pytest.mark.skipif(os.environ.get('ETL_AI_LIVE_MODEL') != '1',
                                reason='requires explicit operator live-model gate')


def test_synthetic_proposal_survives_controller_restart_and_persists(queue_project):
    _, _, uid, base, payload = queue_project
    project_id = UUID(base.rsplit('/', 1)[-1])
    revision_id = UUID(payload['revision_id'])
    with connect() as conn:
        revision = conn.execute('SELECT digest FROM revisions WHERE id=%s',
                                (revision_id,)).fetchone()
        request = ProposalInput(
            version='p3-proposal-input-v1', data_policy='SYNTHETIC',
            revision_digest=revision['digest'],
            requirements_text=('使用合成來源 synthetic_customers。依 region 分組，計算每個 '
                               'region 的筆數，輸出 region 與 customer_count；只提出設計規則，不執行。'),
            sources=[{'name': 'synthetic_customers', 'fields': [
                {'name': 'region', 'type': 'STRING', 'description': '合成區域代碼'},
                {'name': 'customer_id', 'type': 'STRING', 'description': '合成客戶代碼'},
            ]}],
        )
        task = queue.enqueue_proposal(conn, Actor(UUID(uid)), project_id,
                                      UUID(payload['job_id']), revision_id,
                                      UUID(payload['environment_id']), request,
                                      'gpt-6.1-sol')
    command = [sys.executable, '-m', 'app.ai_worker', '--once']
    before = subprocess.run(command, env={**os.environ,
                            'ETL_AI_MODEL_SOCKET': '/tmp/absent-model.sock'},
                            capture_output=True, text=True, timeout=15, check=False)
    assert before.returncode == 0, before.stderr
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'QUEUED'
    socket_path = Path('/run/etl-ai-model/model.sock')
    assert ModelSocket(socket_path).ready()
    restarted = subprocess.run(command, env={**os.environ,
                               'ETL_AI_MODEL_SOCKET': str(socket_path)},
                               capture_output=True, text=True, timeout=630, check=False)
    assert restarted.returncode == 0, restarted.stderr
    with connect() as conn:
        row = conn.execute('SELECT status,epoch FROM queue_tasks WHERE id=%s',
                           (task['id'],)).fetchone()
        result = conn.execute('SELECT * FROM ai_proposal_results WHERE task_id=%s',
                              (task['id'],)).fetchone()
        assert row['status'] == 'SUCCEEDED' and row['epoch'] == 1
        assert result and result['epoch'] == 1
        assert result['input_digest'] == task['input_digest']
        assert result['proposal_digest'] == digest(result['proposal'])
        assert result['usage']['input_tokens'] > 0
        assert any(rule['operation'] == 'AGGREGATE' and rule['evidence_refs']
                   for rule in result['proposal']['proposed_rules'])
        assert not conn.execute('SELECT 1 FROM ai_proposal_failures WHERE task_id=%s',
                                (task['id'],)).fetchone()
    assert queue.claim('AI', uuid4(), 'AI_PROPOSAL') is None
    print('P3_QUEUE_EVIDENCE:' + json.dumps({
        'task_id': str(task['id']), 'epoch': row['epoch'],
        'input_digest': result['input_digest'],
        'proposal_digest': result['proposal_digest'],
        'usage': result['usage'], 'status': row['status'],
    }, sort_keys=True))
