import json
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app import queue
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_execution_runs import setup_run
from test_p4_activation import gate
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def ready(review_project, tmp_path, admin, monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUN_ISSUANCE', 'enabled')
    platform, owner, operator, operator_id, base, job, _, _, route, approval = setup_run(
        review_project, tmp_path, admin)
    issued = operator.post(route, json=approval, headers={'If-Match': '"2"'})
    assert issued.status_code == 201, issued.text
    run = issued.json()
    body = {'job_id': job, 'revision_id': run['revision_id'],
            'environment_id': run['environment_id'], 'kind': 'HOP',
            'purpose': 'EXECUTE', 'run_id': run['id']}
    return platform, owner, operator, operator_id, base, run, body


def test_p4_queue_requires_one_scoped_run_and_idempotency(review_project, tmp_path,
                                                          admin, monkeypatch):
    platform, owner, operator, _, base, run, body = ready(review_project, tmp_path,
                                                         admin, monkeypatch)
    path = base + '/queue'
    key = str(uuid4())
    assert operator.post(path, json=body, headers={'Idempotency-Key': key}).json()[
        'error']['code'] == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    assert operator.post(path, json={**body, 'run_id': str(uuid4())}).status_code == 404
    assert operator.post(path, json={**body, 'job_id': str(uuid4())}).json()[
        'error']['code'] == 'RUN_SCOPE_MISMATCH'
    assert operator.post(path, json={**body, 'kind': 'AI'}).status_code == 422
    assert owner.post(path, json=body).status_code == 403
    assert platform.get(path).status_code == 403
    created = operator.post(path, json=body, headers={'Idempotency-Key': key})
    assert created.status_code == 201, created.text
    task = created.json()
    assert task['run_id'] == run['id'] and task['connection_id'] == run['connection_id']
    assert task['purpose'] == 'P4_EXECUTION' and task['status'] == 'QUEUED'
    assert 'lease_digest' not in task and 'worker_id' not in task
    assert operator.post(path, json=body, headers={'Idempotency-Key': key}).json() == task
    assert operator.post(path, json={**body, 'job_id': str(uuid4())},
                         headers={'Idempotency-Key': key}).json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    assert operator.post(path, json={**body, 'run_id': str(uuid4())},
                         headers={'Idempotency-Key': key}).status_code == 404
    assert operator.post(path, json=body).json()['error']['code'] == 'RUN_ALREADY_QUEUED'
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='P4_EXECUTION'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='queue_enqueued'").fetchone()['n'] == 1


def test_p4_claim_is_fenced_and_unknown_holds_slot(review_project, tmp_path,
                                                   admin, monkeypatch):
    _, _, operator, _, base, _, body = ready(review_project, tmp_path, admin,
                                             monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    task = operator.post(base + '/queue', json=body).json()
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: queue.claim('HOP', uuid4(), 'P4_EXECUTION'),
                               range(4)))
    chosen = [item for item in claims if item]
    assert len(chosen) == 1 and str(chosen[0]['id']) == task['id']
    claimed = chosen[0]
    with pytest.raises(DomainError) as wrong:
        queue.worker_update(claimed['id'], claimed['worker_id'], claimed['epoch'], 'wrong')
    assert wrong.value.code == 'WORKER_FENCED'
    with pytest.raises(DomainError) as finish:
        queue.worker_update(claimed['id'], claimed['worker_id'], claimed['epoch'],
                            claimed['lease_token'], finish=True)
    assert finish.value.code == 'WORKER_PURPOSE_MISMATCH'
    queue.worker_update(claimed['id'], claimed['worker_id'], claimed['epoch'],
                        claimed['lease_token'])
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",
                     (task['id'],))
    assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
    with connect() as conn:
        row = conn.execute('SELECT status,epoch FROM queue_tasks WHERE id=%s',
                           (task['id'],)).fetchone()
        assert row['status'] == 'UNKNOWN' and row['epoch'] == claimed['epoch']
        assert conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                            (body['run_id'],)).fetchone()['state'] == 'ISSUED'
    with pytest.raises(DomainError) as stale:
        queue.worker_update(claimed['id'], claimed['worker_id'], claimed['epoch'],
                            claimed['lease_token'])
    assert stale.value.code == 'WORKER_FENCED'


def test_p4_rechecks_grant_and_permission_at_claim(review_project, tmp_path,
                                                   admin, monkeypatch):
    _, owner, operator, operator_id, base, run, body = ready(review_project,
                                                            tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    task = operator.post(base + '/queue', json=body).json()
    assert owner.put(base + f'/environments/{run["environment_id"]}/grants/{operator_id}',
                     json={'actions': []}).status_code == 200
    assert operator.post(base + '/queue', json=body).status_code == 403
    assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
    with connect() as conn:
        assert conn.execute('SELECT status,reconciliation FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['reconciliation'] == 'ENVIRONMENT_ACCESS_DENIED'
        assert conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                            (run['id'],)).fetchone()['state'] == 'ISSUED'


def test_p4_revoked_grant_cancels_queued_task(review_project, tmp_path, admin,
                                              monkeypatch):
    _, _, operator, _, base, run, body = ready(review_project, tmp_path,
                                               admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    task = operator.post(base + '/queue', json=body).json()
    with connect() as conn:
        conn.execute("UPDATE execution_grants SET state='REVOKED' WHERE run_id=%s",
                     (run['id'],))
    assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
    with connect() as conn:
        row = conn.execute('SELECT status,reconciliation FROM queue_tasks WHERE id=%s',
                           (task['id'],)).fetchone()
        assert row == {'status': 'CANCELLED', 'reconciliation': 'RUN_GRANT_UNAVAILABLE'}


def test_p4_host_gate_executes_real_binding_query(review_project, tmp_path, admin,
                                                  monkeypatch):
    _, _, operator, _, base, run, body = ready(review_project, tmp_path,
                                               admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    task = operator.post(base + '/queue', json=body).json()
    claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
    assert str(claimed['id']) == task['id']

    def isolated_psql(args, **_kwargs):
        if args[:2] == ['docker', 'compose']:
            return SimpleNamespace(stdout='isolated-db')
        assert args[:4] == ['docker', 'exec', 'isolated-db', 'psql']
        statement = args[args.index('-c') + 1]
        with connect() as conn:
            row = conn.execute(statement).fetchone()
        return SimpleNamespace(stdout=json.dumps(row['json_build_object']) if row else '')

    monkeypatch.setattr(gate.subprocess, 'run', isolated_psql)
    binding = gate.task_binding(task['id'], str(claimed['worker_id']),
                                claimed['epoch'], claimed['lease_token'])
    assert binding['run_id'] == run['id'] and binding['connection_id'] == run['connection_id']
    with connect() as conn:
        conn.execute("UPDATE execution_grants SET state='REVOKED' WHERE run_id=%s",
                     (run['id'],))
    with pytest.raises(RuntimeError, match='lease not current'):
        gate.task_binding(task['id'], str(claimed['worker_id']),
                          claimed['epoch'], claimed['lease_token'])
