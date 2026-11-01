"""Reserve one final/ledger attempt after independent staging verification.

No Vertica write occurs here. The external writer must use this committed row,
recheck the host gate, and keep an ambiguous result UNKNOWN without replay.
"""
import os
import secrets
from uuid import UUID

from psycopg.types.json import Jsonb

from app import execution_runs, p4_write_intent
from app.access import Actor
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.identity import token_digest
from app.p4_publication_contract import publication_contract


def _reject(code, message):
    raise DomainError(409, code, message)


def reserve_once(task_id: UUID, worker_id: UUID, epoch: int, lease_token: str):
    """Commit a unique immutable attempt and return only pinned, safe facts."""
    if os.environ.get('ETL_AI_P4_PUBLICATION_ATTEMPT') != 'enabled':
        _reject('CAPABILITY_NOT_READY', 'P4 最終發布尚未開放。')
    if (not isinstance(task_id, UUID) or not isinstance(worker_id, UUID)
            or type(epoch) is not int or epoch < 1 or not isinstance(lease_token, str)
            or not 32 <= len(lease_token) <= 256 or '\r' in lease_token
            or '\n' in lease_token):
        _reject('WORKER_FENCED', '工作租約無效。')
    with connect() as conn:
        control = conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
        if not control or control['paused']:
            _reject('EXECUTION_PAUSED', '平台目前暫停執行。')
        task = conn.execute('''SELECT *,heartbeat_at>now()-interval '20 seconds' fresh
            FROM queue_tasks WHERE id=%s FOR UPDATE''', (task_id,)).fetchone()
        if (not task or task['status'] != 'RUNNING' or task['kind'] != 'HOP'
                or task['purpose'] != 'P4_EXECUTION' or task['worker_id'] != worker_id
                or task['epoch'] != epoch or not task['fresh'] or not task['lease_digest']
                or not secrets.compare_digest(task['lease_digest'], token_digest(lease_token))):
            _reject('WORKER_FENCED', '工作已失聯或租約不符。')
        intent = conn.execute('''SELECT * FROM execution_write_intents
            WHERE project_id=%s AND task_id=%s AND epoch=%s AND worker_id=%s
            FOR SHARE''', (task['project_id'], task_id, epoch, worker_id)).fetchone()
        if not intent or intent['run_id'] != task['run_id']:
            _reject('P4_INTENT_SCOPE_CHANGED', '一次寫入意圖與工作不一致。')
        if conn.execute('SELECT 1 FROM execution_publication_attempts WHERE intent_id=%s',
                        (intent['id'],)).fetchone():
            _reject('P4_PUBLICATION_ATTEMPT_EXISTS',
                    '本次發布已開始，需先核對，不得重送。')
        grant = conn.execute('''SELECT state,task_id,epoch,consumed_at
            FROM execution_grants WHERE run_id=%s FOR SHARE''',
            (intent['run_id'],)).fetchone()
        if (not grant or grant['state'] != 'CONSUMED' or not grant['consumed_at']
                or grant['task_id'] != task_id or grant['epoch'] != epoch):
            _reject('P4_INTENT_SCOPE_CHANGED', '一次授權與工作不一致。')
        run = conn.execute('''SELECT * FROM execution_runs
            WHERE project_id=%s AND id=%s''',
            (task['project_id'], intent['run_id'])).fetchone()
        if (not run or run['fingerprint'] != intent['run_fingerprint']
                or digest(run['snapshot']) != run['fingerprint']
                or run['id'] != task['run_id'] or run['job_id'] != task['job_id']
                or run['revision_id'] != task['revision_id']
                or run['environment_id'] != task['environment_id']
                or run['connection_id'] != task['connection_id']
                or run['requested_by'] != task['created_by']):
            _reject('RUN_SCOPE_MISMATCH', 'Run 與工作範圍不一致。')
        actor = Actor(run['requested_by'], run['snapshot']['requester_auth_version'])
        execution_runs.run_access(conn, actor, run['project_id'], run['job_id'], run['id'])
        execution_runs.approved_snapshot(
            conn, run['project_id'], run['job_id'], run['approval_id'],
            run['snapshot']['approval_fingerprint'])
        live_snapshot, scope_digest, snapshot_digest = p4_write_intent.publication_snapshot(
            conn, run)
        plan = conn.execute('''SELECT * FROM execution_publication_plans
            WHERE intent_id=%s AND project_id=%s AND run_id=%s FOR SHARE''',
            (intent['id'], run['project_id'], run['id'])).fetchone()
        if (not plan or plan['scope_digest'] != scope_digest
                or plan['snapshot_digest'] != snapshot_digest
                or plan['snapshot'] != live_snapshot
                or plan['candidate_id'] != run['candidate_id']
                or plan['environment_id'] != run['environment_id']
                or plan['connection_id'] != run['connection_id']):
            _reject('P4_PUBLICATION_BASIS_CHANGED',
                    '已保留的實體目的地或候選產物已改變。')
        staging = conn.execute('''SELECT * FROM execution_staging_attempts
            WHERE intent_id=%s AND project_id=%s AND run_id=%s FOR SHARE''',
            (intent['id'], run['project_id'], run['id'])).fetchone()
        verification = conn.execute('''SELECT * FROM execution_staging_verifications
            WHERE intent_id=%s AND project_id=%s AND run_id=%s FOR SHARE''',
            (intent['id'], run['project_id'], run['id'])).fetchone()
        if (not staging or not verification or verification['task_id'] != task_id
                or verification['epoch'] != epoch
                or verification['worker_id'] != worker_id):
            _reject('P4_STAGING_VERIFICATION_REQUIRED',
                    '缺少同一工作與租約的獨立 staging 核對。')
        contract = publication_contract(plan, staging, verification)
        fingerprint = digest(contract)
        conn.execute('''INSERT INTO execution_publication_attempts
            (intent_id,project_id,run_id,task_id,epoch,worker_id,scope_digest,
             contract,contract_digest,expected_rows)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (intent['id'], task['project_id'], run['id'], task_id, epoch,
             worker_id, scope_digest, Jsonb(contract), fingerprint,
             contract['expected_rows']))
        emit(conn, task['created_by'], task['project_id'], 'p4_publication_attempt_started',
             intent['id'], {'run_id': str(run['id']), 'task_id': str(task_id),
                            'epoch': epoch, 'scope_digest': scope_digest,
                            'contract_digest': fingerprint, 'external_result': 'UNKNOWN'},
             recipients=[task['created_by']])
        return {'status': 'PUBLICATION_ATTEMPT_RESERVED',
                'run_id': str(run['id']), 'task_id': str(task_id), 'epoch': epoch,
                'intent_id': str(intent['id']), 'scope_digest': scope_digest,
                'contract_digest': fingerprint, 'contract': contract,
                'external_result': 'UNKNOWN',
                'final_write': False, 'automatic_replay': False}
