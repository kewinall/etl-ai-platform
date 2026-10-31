"""Immutable TRIAL Run requests and short-lived, unconsumed one-test grants."""
import os
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import reviews, service
from app.access import Actor, authorize_data, authorize_environment, valid_actor
from app.contracts import DomainError, digest
from app.events import emit


def run_access(conn, actor, project_id, job_id, run_id):
    authorize_data(conn,actor,project_id)
    run=conn.execute('''SELECT * FROM execution_runs
        WHERE project_id=%s AND job_id=%s AND id=%s''',
        (project_id,job_id,run_id)).fetchone()
    if not run:
        raise DomainError(404,'RUN_NOT_FOUND','找不到此作業的執行確認。')
    authorize_environment(conn,actor,project_id,run['environment_id'],'execute')
    return run


def access(conn, actor, project_id, job_id, approval_id):
    authorize_data(conn, actor, project_id)
    row = conn.execute('''SELECT r.environment_id FROM approvals a
        JOIN review_items r ON r.id=a.review_id
        WHERE a.project_id=%s AND a.id=%s AND r.project_id=%s AND r.job_id=%s
          AND r.stage=4''', (project_id,approval_id,project_id,job_id)).fetchone()
    if not row:
        raise DomainError(404,'S4_APPROVAL_NOT_FOUND','找不到此作業的 S4 核准。')
    authorize_environment(conn,actor,project_id,row['environment_id'],'execute')


def approved_snapshot(conn,project_id,job_id,approval_id,fingerprint,etag=None):
    initial=conn.execute('''SELECT r.job_id FROM approvals a
        JOIN review_items r ON r.id=a.review_id
        WHERE a.project_id=%s AND a.id=%s AND r.project_id=%s AND r.job_id=%s
          AND r.stage=4''',(project_id,approval_id,project_id,job_id)).fetchone()
    if not initial:
        raise DomainError(404,'S4_APPROVAL_NOT_FOUND','找不到此作業的 S4 核准。')
    current=service.job(conn,project_id,job_id,lock=True)
    row=conn.execute('''SELECT a.id approval_id,a.fingerprint approval_fingerprint,
        r.*,i.approval_id invalidated
        FROM approvals a JOIN review_items r ON r.id=a.review_id
        LEFT JOIN approval_invalidations i ON i.approval_id=a.id
        WHERE a.project_id=%s AND a.id=%s AND r.project_id=%s AND r.job_id=%s
          AND r.stage=4 FOR SHARE OF a,r''',
        (project_id,approval_id,project_id,job_id)).fetchone()
    if (not row or row['status']!='APPROVED' or row['invalidated']
            or row['revision_id']!=current['head_revision_id']
            or row['approval_fingerprint']!=row['fingerprint']
            or row['fingerprint']!=fingerprint
            or etag is not None and etag!=f'"{row["version"]}"'):
        raise DomainError(409,'S4_APPROVAL_STALE','S4 核准或頁面版本已失效。')
    saved=row['snapshot']
    required=('candidate_id','evaluation_receipt_id','connection_id')
    if digest(saved)!=row['fingerprint'] or any(key not in saved for key in required):
        raise DomainError(409,'S4_APPROVAL_STALE','S4 核准快照不完整。')
    context={key:saved[key] for key in required}
    live=reviews.snapshot(conn,project_id,job_id,row['revision_id'],
                          row['environment_id'],4,[],execution_context=context)
    if digest(live)!=row['fingerprint'] or live!=saved:
        raise DomainError(409,'S4_APPROVAL_STALE','S4 核准依據已改變。')
    if live['mode']!='TRIAL':
        raise DomainError(409,'RUN_MODE_NOT_READY','正式模式尚未具備執行條件。')
    return row,live


def issue(conn,actor,project_id,job_id,approval_id,fingerprint,etag):
    if os.environ.get('ETL_AI_P4_RUN_ISSUANCE')!='enabled':
        raise DomainError(409,'CAPABILITY_NOT_READY','一次執行授權尚未開放。')
    control=conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
    if control['paused']:
        raise DomainError(409,'EXECUTION_PAUSED','平台目前暫停新增執行授權。')
    access(conn,actor,project_id,job_id,approval_id)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','執行確認必須附帶 S4 版本。')
    review,s4=approved_snapshot(conn,project_id,job_id,approval_id,fingerprint,etag)
    requester_version=valid_actor(conn,actor)['auth_version']
    snapshot={**s4,'approval_id':str(approval_id),
              'approval_fingerprint':review['fingerprint'],
              'requested_by':str(actor.id),
              'requester_auth_version':requester_version,'run_kind':'TRIAL_ONCE',
              'grant_policy':'CONSUME_AT_WRITE_BOUNDARY',
              'dispatch_ready':False,'write_authorized':False}
    run=conn.execute('''INSERT INTO execution_runs
        (id,project_id,job_id,revision_id,environment_id,approval_id,
         candidate_id,evaluation_receipt_id,connection_id,requested_by,mode,
         snapshot,fingerprint)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'TRIAL',%s,%s)
        ON CONFLICT (approval_id) DO NOTHING RETURNING *''',
        (uuid4(),project_id,job_id,review['revision_id'],review['environment_id'],
         approval_id,s4['candidate_id'],s4['evaluation_receipt_id'],
         s4['connection_id'],actor.id,Jsonb(snapshot),digest(snapshot))).fetchone()
    if not run:
        raise DomainError(409,'RUN_ALREADY_ISSUED','此 S4 核准已有一次執行授權。')
    grant=conn.execute('''INSERT INTO execution_grants(run_id,expires_at)
        VALUES (%s,now()+interval '15 minutes') RETURNING *''',(run['id'],)).fetchone()
    emit(conn,actor.id,project_id,'run_grant_issued',run['id'],
         {'approval_id':str(approval_id),'candidate_id':s4['candidate_id'],
          'connection_id':s4['connection_id'],'expires_at':grant['expires_at'].isoformat(),
          'dispatch_ready':False},recipients=[actor.id,review['submitted_by']])
    return public_run(run,grant)


def public_run(run,grant,task=None):
    return {key:run[key] for key in ('id','project_id','job_id','revision_id',
        'environment_id','approval_id','candidate_id','evaluation_receipt_id',
        'connection_id','requested_by','mode','snapshot','fingerprint','created_at')} | {
        'grant_state':grant['state'],'grant_expires_at':grant['expires_at'],
        'dispatch_ready':False,'write_authorized':False} | ({
        'task_id':task['id'],'task_status':task['status'],
        'reconciliation_required':task['status'] in {'RUNNING','UNKNOWN'}
    } if task else {})


def revoke(conn,actor,project_id,job_id,run_id,reason):
    # Claim, expiry, and grant revocation serialize on the queue control row.
    conn.execute('SELECT 1 FROM queue_control WHERE singleton FOR UPDATE')
    run=run_access(conn,actor,project_id,job_id,run_id)
    if run['requested_by']!=actor.id:
        raise DomainError(403,'RUN_REQUESTER_REQUIRED','只有 Run 申請者可撤銷授權。')
    grant=conn.execute('SELECT * FROM execution_grants WHERE run_id=%s FOR UPDATE',
                       (run_id,)).fetchone()
    if not grant or grant['state']!='ISSUED':
        raise DomainError(409,'RUN_GRANT_UNAVAILABLE','此授權已撤銷或消耗。')
    task=conn.execute('SELECT * FROM queue_tasks WHERE run_id=%s FOR UPDATE',
                      (run_id,)).fetchone()
    changed=conn.execute("UPDATE execution_grants SET state='REVOKED' WHERE run_id=%s RETURNING *",
                         (run_id,)).fetchone()
    if task and task['status']=='QUEUED':
        task=conn.execute("""UPDATE queue_tasks SET status='CANCELLED',finished_at=now(),
            reconciliation='RUN_GRANT_REVOKED' WHERE id=%s RETURNING *""",
            (task['id'],)).fetchone()
    emit(conn,actor.id,project_id,'run_grant_revoked',run_id,{
        'reason':reason,'task_id':str(task['id']) if task else None,
        'task_status':task['status'] if task else None,
        'reconciliation_required':bool(task and task['status'] in {'RUNNING','UNKNOWN'})},
        recipients=[actor.id])
    return public_run(run,changed,task)


def eligible(conn,project_id,run_id):
    """Recheck before a future queue claim; this never consumes the grant."""
    control=conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
    if control['paused']:
        raise DomainError(409,'EXECUTION_PAUSED','平台目前暫停執行。')
    run=conn.execute('SELECT * FROM execution_runs WHERE project_id=%s AND id=%s',
                     (project_id,run_id)).fetchone()
    if not run:
        raise DomainError(404,'RUN_NOT_FOUND','找不到此專案的執行確認。')
    grant=conn.execute('''SELECT *,expires_at>now() fresh FROM execution_grants
        WHERE run_id=%s FOR SHARE''',(run_id,)).fetchone()
    if not grant or grant['state']!='ISSUED' or not grant['fresh']:
        raise DomainError(409,'RUN_GRANT_UNAVAILABLE','一次授權已消耗、撤銷或過期。')
    actor=Actor(run['requested_by'],run['snapshot']['requester_auth_version'])
    access(conn,actor,project_id,run['job_id'],run['approval_id'])
    _,s4=approved_snapshot(conn,project_id,run['job_id'],run['approval_id'],
                           run['snapshot']['approval_fingerprint'])
    expected={**s4,'approval_id':str(run['approval_id']),
              'approval_fingerprint':run['snapshot']['approval_fingerprint'],
              'requested_by':str(run['requested_by']),
              'requester_auth_version':run['snapshot']['requester_auth_version'],
              'run_kind':'TRIAL_ONCE',
              'grant_policy':'CONSUME_AT_WRITE_BOUNDARY',
              'dispatch_ready':False,'write_authorized':False}
    if (digest(run['snapshot'])!=run['fingerprint'] or
            run['snapshot']!=expected):
        raise DomainError(409,'RUN_SNAPSHOT_CHANGED','執行快照與目前證據不一致。')
    return run,grant
