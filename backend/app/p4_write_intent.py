"""Consume one P4 grant with an immutable intent immediately before a writer.

No external write is performed here. The caller must keep the result UNKNOWN
until an independent Vertica verifier proves the outcome.
"""
import argparse
import json
import os
import secrets
import sys
from hashlib import sha256
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app import execution_runs, p3_candidates
from app.contracts import DomainError, digest
from app.db import connect
from app.design_contract import Target
from app.events import emit
from app.identity import token_digest
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA, STAGING_SCHEMA


def publication_snapshot(conn, run):
    """Reserve the physical destination/batch, independent of connection aliases."""
    candidate = conn.execute('''SELECT * FROM generated_candidates
        WHERE project_id=%s AND id=%s AND job_id=%s AND environment_id=%s
        FOR SHARE''', (run['project_id'],run['candidate_id'],run['job_id'],
                      run['environment_id'])).fetchone()
    connection = conn.execute('''SELECT * FROM environment_connections
        WHERE project_id=%s AND environment_id=%s AND id=%s FOR SHARE''',
        (run['project_id'],run['environment_id'],run['connection_id'])).fetchone()
    if not candidate or not connection:
        raise DomainError(409,'P4_PUBLICATION_BASIS_CHANGED',
                          '候選產物或目標連線已改變。')
    status = p3_candidates.status(conn,candidate)
    if not status['basis_current']:
        raise DomainError(409,'P4_PUBLICATION_BASIS_CHANGED',
                          '候選產物已失效。')
    if (sha256(candidate['hpl_bytes']).hexdigest()!=candidate['hpl_sha256']
            or digest(candidate['dataset_snapshot'])!=candidate['dataset_digest']):
        raise DomainError(409,'P4_PUBLICATION_BASIS_CHANGED',
                          '候選產物內容不符。')
    try:
        target = Target.model_validate(candidate['manifest']['target_spec'])
        batch = candidate['dataset_snapshot']
        business_date, batch_code = batch['business_date'], batch['batch_code']
    except (KeyError,TypeError,ValueError) as error:
        raise DomainError(409,'P4_PUBLICATION_BASIS_CHANGED',
                          '目標或批次資料不完整。') from error
    if (target.connection_ref != connection['connection_ref']
            or target.mode != 'APPEND' or target.error_policy != 'REJECT_BATCH'
            or connection['credential_state'] != 'ACTIVE'
            or connection['engine'] != 'VERTICA'
            or connection['endpoint_host'] != 'vertica-lab'
            or connection['endpoint_port'] != 5433
            or connection['database_name'] != 'AIServer'):
        raise DomainError(409,'P4_PUBLICATION_TARGET_MISMATCH',
                          '核准目標與目前試用連線不一致。')
    # The complete physical key intentionally omits project, job, revision and
    # connection ID. All aliases of the same Vertica target/batch collide.
    scope = {'engine':'VERTICA','host':'vertica-lab','port':5433,
             'database':'AIServer','schema':target.schema_name.lower(),
             'table':target.table_name.lower(),'business_date':business_date,
             'batch_code':batch_code}
    stage_mode = os.environ.get('ETL_AI_P4_RUNTIME_STAGE')
    if stage_mode not in (None, 'enabled'):
        raise DomainError(409, 'P4_STAGING_MODE_INVALID',
                          'staging 模式設定不正確。')
    staging_schema = RUNTIME_STAGING_SCHEMA if stage_mode == 'enabled' else STAGING_SCHEMA
    # Match the single-source normalization used by bind_staging. The QA
    # manifest is itself the pinned source binding when no list is present.
    source_bindings = candidate['manifest'].get('source_bindings')
    if source_bindings is None:
        source_bindings = [candidate['manifest']]
    snapshot = {'scope':scope,'staging_schema':staging_schema,
                'candidate_id':str(candidate['id']),
                'candidate_hpl_sha256':candidate['hpl_sha256'],
                'candidate_manifest_digest':candidate['manifest_digest'],
                'dataset_digest':candidate['dataset_digest'],
                'source_bindings':source_bindings,
                'target_spec':target.model_dump()}
    return snapshot,digest(scope),digest(snapshot)


def begin_write(task_id: UUID, worker_id: UUID, epoch: int, lease_token: str):
    if os.environ.get('ETL_AI_P4_WRITE_INTENT') != 'enabled':
        raise DomainError(409, 'CAPABILITY_NOT_READY', 'P4 寫入意圖尚未開放。')
    if epoch < 1 or not isinstance(lease_token, str) or not 32 <= len(lease_token) <= 256:
        raise DomainError(409, 'WORKER_FENCED', '工作租約無效。')
    with connect() as conn:
        control = conn.execute('SELECT paused FROM queue_control WHERE singleton FOR UPDATE').fetchone()
        if not control or control['paused']:
            raise DomainError(409, 'EXECUTION_PAUSED', '平台目前暫停執行。')
        task = conn.execute('''SELECT *,heartbeat_at>now()-interval '20 seconds' fresh
            FROM queue_tasks WHERE id=%s FOR UPDATE''', (task_id,)).fetchone()
        if (not task or task['status'] != 'RUNNING' or task['kind'] != 'HOP'
                or task['purpose'] != 'P4_EXECUTION' or task['worker_id'] != worker_id
                or task['epoch'] != epoch or not task['fresh'] or not task['lease_digest']
                or not secrets.compare_digest(task['lease_digest'], token_digest(lease_token))):
            raise DomainError(409, 'WORKER_FENCED', '工作已失聯或租約不符。')
        run, _ = execution_runs.eligible(conn, task['project_id'], task['run_id'])
        if (run['job_id'] != task['job_id'] or run['revision_id'] != task['revision_id']
                or run['environment_id'] != task['environment_id']
                or run['connection_id'] != task['connection_id']
                or run['requested_by'] != task['created_by']):
            raise DomainError(409, 'RUN_SCOPE_MISMATCH', '執行確認與工作範圍不一致。')
        snapshot,scope_digest,snapshot_digest = publication_snapshot(conn,run)
        if conn.execute('SELECT 1 FROM execution_publication_plans WHERE scope_digest=%s',
                        (scope_digest,)).fetchone():
            raise DomainError(409,'P4_SCOPE_ALREADY_RESERVED',
                              '同一目標與業務批次已有發布記錄，禁止重送。')
        consumed = conn.execute('''UPDATE execution_grants
            SET state='CONSUMED',consumed_at=now(),task_id=%s,epoch=%s
            WHERE run_id=%s AND state='ISSUED' AND expires_at>now()
            RETURNING consumed_at''', (task_id,epoch,run['id'])).fetchone()
        if not consumed:
            raise DomainError(409, 'RUN_GRANT_UNAVAILABLE', '一次授權已使用或過期。')
        intent_id = uuid4()
        conn.execute('''INSERT INTO execution_write_intents
            (id,project_id,run_id,task_id,epoch,worker_id,run_fingerprint)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (intent_id,task['project_id'],run['id'],task_id,epoch,worker_id,
             run['fingerprint']))
        try:
            conn.execute('''INSERT INTO execution_publication_plans
                (intent_id,project_id,run_id,candidate_id,environment_id,connection_id,
                 scope_digest,snapshot,snapshot_digest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (intent_id,task['project_id'],run['id'],run['candidate_id'],
                 run['environment_id'],run['connection_id'],scope_digest,
                 Jsonb(snapshot),snapshot_digest))
        except UniqueViolation:
            raise DomainError(409,'P4_SCOPE_ALREADY_RESERVED',
                              '同一目標與業務批次已有發布記錄，禁止重送。') from None
        emit(conn,task['created_by'],task['project_id'],'p4_write_intent_created',
             intent_id,{'run_id':str(run['id']),'task_id':str(task_id),
                        'epoch':epoch,'grant_consumed':True,
                        'scope_digest':scope_digest},
             recipients=[task['created_by']])
        return {'intent_id':str(intent_id),'run_id':str(run['id']),
                'task_id':str(task_id),'epoch':epoch,'grant_consumed':True,
                'scope_digest':scope_digest,'publication_plan_digest':snapshot_digest,
                'write_authorized':False,'external_result':'UNKNOWN'}


def main():
    parser = argparse.ArgumentParser(description='Consume a P4 grant; no external write')
    parser.add_argument('--task-id', required=True, type=UUID)
    parser.add_argument('--worker-id', required=True, type=UUID)
    parser.add_argument('--epoch', required=True, type=int)
    args = parser.parse_args()
    try:
        lease = sys.stdin.readline(257).rstrip('\n')
        print(json.dumps(begin_write(args.task_id,args.worker_id,args.epoch,lease)))
    except (DomainError,ValueError) as error:
        code = error.code if isinstance(error,DomainError) else 'INVALID_ARGUMENT'
        print('P4 write intent refused: ' + code,file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
