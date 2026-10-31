"""Reserve one Run-bound staging attempt and return an in-memory sealed bundle.

No Hop execution or Vertica access occurs here. The caller may start one
external writer only after this transaction commits and all host gates pass.
"""
import os
import secrets
from hashlib import sha256
from uuid import UUID

from psycopg.types.json import Jsonb

from app import execution_runs, p3_candidates, p4_write_intent
from app.access import Actor
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.identity import token_digest
from app.p4_staging_bind import bind_staging


def prepare_once(task_id: UUID, worker_id: UUID, epoch: int, lease_token: str):
    """Seal source/HPL bytes to one consumed intent; never retry after commit."""
    if os.environ.get('ETL_AI_P4_STAGING_PREPARE') != 'enabled':
        raise DomainError(409, 'CAPABILITY_NOT_READY', 'P4 staging 嘗試尚未開放。')
    if (epoch < 1 or not isinstance(lease_token, str)
            or not 32 <= len(lease_token) <= 256):
        raise DomainError(409, 'WORKER_FENCED', '工作租約無效。')
    with connect() as conn:
        control = conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
        if not control or control['paused']:
            raise DomainError(409, 'EXECUTION_PAUSED', '平台目前暫停執行。')
        task = conn.execute('''SELECT *,heartbeat_at>now()-interval '20 seconds' fresh
            FROM queue_tasks WHERE id=%s FOR UPDATE''', (task_id,)).fetchone()
        if (not task or task['status'] != 'RUNNING' or task['kind'] != 'HOP'
                or task['purpose'] != 'P4_EXECUTION' or task['worker_id'] != worker_id
                or task['epoch'] != epoch or not task['fresh'] or not task['lease_digest']
                or not secrets.compare_digest(task['lease_digest'], token_digest(lease_token))):
            raise DomainError(409, 'WORKER_FENCED', '工作已失聯或租約不符。')
        intent = conn.execute('''SELECT * FROM execution_write_intents
            WHERE project_id=%s AND task_id=%s AND epoch=%s AND worker_id=%s
            FOR SHARE''', (task['project_id'], task_id, epoch, worker_id)).fetchone()
        if not intent:
            raise DomainError(409, 'P4_INTENT_REQUIRED', '尚無本次工作的一次寫入意圖。')
        if conn.execute('SELECT 1 FROM execution_staging_attempts WHERE intent_id=%s',
                        (intent['id'],)).fetchone():
            raise DomainError(409, 'P4_STAGING_ATTEMPT_EXISTS',
                              '本次 staging 已開始，需先核對，不得重送。')
        grant = conn.execute('''SELECT state,task_id,epoch,consumed_at
            FROM execution_grants WHERE run_id=%s FOR SHARE''',
            (intent['run_id'],)).fetchone()
        if (not grant or grant['state'] != 'CONSUMED' or not grant['consumed_at']
                or grant['task_id'] != task_id or grant['epoch'] != epoch):
            raise DomainError(409, 'P4_INTENT_SCOPE_CHANGED', '一次授權與工作不一致。')
        run = conn.execute('''SELECT * FROM execution_runs
            WHERE project_id=%s AND id=%s''',
            (task['project_id'], intent['run_id'])).fetchone()
        if (not run or run['fingerprint'] != intent['run_fingerprint']
                or run['id'] != task['run_id'] or run['job_id'] != task['job_id']
                or run['revision_id'] != task['revision_id']
                or run['environment_id'] != task['environment_id']
                or run['connection_id'] != task['connection_id']
                or run['requested_by'] != task['created_by']):
            raise DomainError(409, 'RUN_SCOPE_MISMATCH', 'Run 與工作範圍不一致。')
        actor = Actor(run['requested_by'], run['snapshot']['requester_auth_version'])
        execution_runs.run_access(conn, actor, run['project_id'], run['job_id'], run['id'])
        execution_runs.approved_snapshot(
            conn, run['project_id'], run['job_id'], run['approval_id'],
            run['snapshot']['approval_fingerprint'])
        live_snapshot, scope_digest, snapshot_digest = p4_write_intent.publication_snapshot(
            conn, run)
        publication = conn.execute('''SELECT * FROM execution_publication_plans
            WHERE intent_id=%s AND project_id=%s AND run_id=%s''',
            (intent['id'], run['project_id'], run['id'])).fetchone()
        if (not publication or publication['scope_digest'] != scope_digest
                or publication['snapshot_digest'] != snapshot_digest
                or publication['snapshot'] != live_snapshot
                or publication['candidate_id'] != run['candidate_id']
                or publication['environment_id'] != run['environment_id']
                or publication['connection_id'] != run['connection_id']):
            raise DomainError(409, 'P4_PUBLICATION_BASIS_CHANGED',
                              '已保留的實體目的地或候選產物已改變。')
        candidate = conn.execute('''SELECT * FROM generated_candidates
            WHERE project_id=%s AND id=%s AND job_id=%s AND environment_id=%s
            FOR SHARE''', (run['project_id'], run['candidate_id'], run['job_id'],
                           run['environment_id'])).fetchone()
        dataset = candidate['dataset_snapshot']
        _, design, approved, compiled, readiness, selected, source_nodes = (
            p3_candidates._approved_context(
                conn, run['project_id'], run['job_id'], candidate['design_revision_id'],
                run['environment_id'], dataset['business_date'], dataset['batch_code']))
        if (design['design_digest'] != candidate['design_digest']
                or approved['approval_id'] != candidate['approval_id']
                or compiled['plan_digest'] != candidate['plan_digest']
                or readiness['dataset_digest'] != candidate['dataset_digest']):
            raise DomainError(409, 'P4_CANDIDATE_BASIS_CHANGED',
                              '候選產物的設計或選用來源已改變。')
        sources = p3_candidates._source_bytes(conn, run['project_id'], selected, source_nodes)
        bound_hpl, manifest = bind_staging(
            compiled, sources, candidate['hpl_bytes'], candidate['manifest'],
            run['id'], staging_schema=publication['snapshot']['staging_schema'])
        if (sha256(bound_hpl).hexdigest() != manifest['bound_hpl_sha256']
                or digest({key: value for key, value in manifest.items()
                           if key != 'manifest_digest'}) != manifest['manifest_digest']):
            raise DomainError(409, 'P4_STAGING_BUNDLE_INVALID',
                              'staging 產物的摘要不一致。')
        conn.execute('''INSERT INTO execution_staging_attempts
            (intent_id,project_id,run_id,bound_hpl_sha256,staging_manifest,
             staging_manifest_digest) VALUES (%s,%s,%s,%s,%s,%s)''',
            (intent['id'], run['project_id'], run['id'],
             manifest['bound_hpl_sha256'], Jsonb(manifest), manifest['manifest_digest']))
        emit(conn, task['created_by'], task['project_id'], 'p4_staging_attempt_started',
             intent['id'], {'run_id': str(run['id']), 'task_id': str(task_id),
                            'epoch': epoch, 'staging_manifest_digest': manifest['manifest_digest'],
                            'external_result': 'UNKNOWN'}, recipients=[task['created_by']])
        return {'intent_id': str(intent['id']), 'run_id': str(run['id']),
                'task_id': str(task_id), 'epoch': epoch, 'hpl': bound_hpl,
                'sources': sources, 'manifest': manifest, 'external_result': 'UNKNOWN'}
