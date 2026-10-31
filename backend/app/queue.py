"""Durable controlled-test and AI proposal queue, without model or ETL execution."""
import os
import re
import secrets
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import execution_runs
from app.access import Actor, authorize, authorize_environment
from app.ai_gateway import ProposalInput
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.identity import token_digest
from app.service import job


def lock_control(conn):
    return conn.execute('SELECT * FROM queue_control WHERE singleton FOR UPDATE').fetchone()


def enqueue(conn, actor, project_id, job_id, revision_id, environment_id, kind, purpose,
            run_id=None):
    # Lock order is control -> job, shared by dispatch and command mutations.
    lock_control(conn)
    connection_id = None
    if purpose == 'P4_EXECUTION':
        if os.environ.get('ETL_AI_P4_QUEUE_BINDING') != 'enabled':
            raise DomainError(409, 'CAPABILITY_NOT_READY', 'P4 派工尚未開放。')
        if kind != 'HOP' or run_id is None:
            raise DomainError(422, 'RUN_BINDING_REQUIRED', 'P4 工作必須綁定 Run。')
        run, _ = execution_runs.eligible(conn, project_id, run_id)
        if (run['requested_by'] != actor.id or run['job_id'] != job_id
                or run['revision_id'] != revision_id
                or run['environment_id'] != environment_id):
            raise DomainError(409, 'RUN_SCOPE_MISMATCH', '執行確認與排入範圍不一致。')
        if conn.execute('SELECT 1 FROM queue_tasks WHERE run_id=%s', (run_id,)).fetchone():
            raise DomainError(409, 'RUN_ALREADY_QUEUED', '此 Run 已有一筆佇列工作。')
        connection_id = run['connection_id']
    elif run_id is not None:
        raise DomainError(422, 'RUN_BINDING_UNEXPECTED', '此類工作不可綁定 Run。')
    elif purpose == 'CONTROLLED_TEST':
        authorize_environment(conn, actor, project_id, environment_id, 'execute')
    elif purpose == 'AI_PROPOSAL' and kind == 'AI':
        authorize(conn, actor, project_id, roles={'project_admin'})
        environment = conn.execute('SELECT mode FROM environments WHERE project_id=%s AND id=%s',
                                   (project_id,environment_id)).fetchone()
        if not environment or environment['mode'] != 'TRIAL':
            raise DomainError(409, 'AI_TRIAL_ONLY', 'AI 提案目前僅供隔離試用環境。')
    else:
        raise DomainError(409, 'CAPABILITY_NOT_READY', '此類工作尚未就緒。')
    current = job(conn, project_id, job_id, lock=True)
    if current['head_revision_id'] != revision_id:
        raise DomainError(409, 'STALE_REVISION', '只能排入目前修訂。')
    conn.execute('INSERT INTO project_queue_limits(project_id) VALUES (%s) ON CONFLICT DO NOTHING', (project_id,))
    limit = conn.execute('SELECT max_pending FROM project_queue_limits WHERE project_id=%s', (project_id,)).fetchone()['max_pending']
    count = conn.execute("SELECT count(*) n FROM queue_tasks WHERE project_id=%s AND status IN ('QUEUED','RUNNING','UNKNOWN')", (project_id,)).fetchone()['n']
    if count >= limit:
        raise DomainError(429, 'PROJECT_QUEUE_FULL', '此專案已達佇列配額。')
    row = conn.execute('''INSERT INTO queue_tasks(id,project_id,job_id,revision_id,environment_id,
        created_by,kind,purpose,connection_id,run_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,revision_id,environment_id,actor.id,kind,purpose,
         connection_id,run_id)).fetchone()
    emit(conn,actor.id,project_id,'queue_enqueued',row['id'],
         {'kind':kind,'purpose':purpose,'run_id':str(run_id) if run_id else None})
    return public_task(row)


def enqueue_proposal(conn, actor, project_id, job_id, revision_id, environment_id, request, model,
                     retry_of=None, retry_generation=0):
    authorize(conn, actor, project_id, roles={'project_admin'})
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', model):
        raise DomainError(409, 'MODEL_NOT_CONFIGURED', '尚未固定試用模型。')
    if not isinstance(request, ProposalInput):
        raise DomainError(422, 'MODEL_INPUT_INVALID', '提案輸入格式不正確。')
    try:
        request = ProposalInput.model_validate(request.model_dump())
    except ValueError as error:
        raise DomainError(422, 'MODEL_INPUT_INVALID', '提案輸入格式不正確。') from error
    current = job(conn, project_id, job_id)
    revision = conn.execute('SELECT digest FROM revisions WHERE project_id=%s AND job_id=%s AND id=%s',
                            (project_id,job_id,revision_id)).fetchone()
    if not revision or current['head_revision_id'] != revision_id or request.revision_digest != revision['digest']:
        raise DomainError(409, 'AI_REVISION_CHANGED', '需求版本已改變，請重新確認送出內容。')
    task = enqueue(conn, actor, project_id, job_id, revision_id, environment_id, 'AI', 'AI_PROPOSAL')
    snapshot = request.model_dump(mode='json')
    fingerprint = digest(snapshot)
    conn.execute('''INSERT INTO ai_proposal_inputs(task_id,project_id,job_id,revision_id,created_by,
        input_digest,model,snapshot,retry_of,retry_generation)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (task['id'],project_id,job_id,revision_id,actor.id,fingerprint,model,Jsonb(snapshot),
         retry_of,retry_generation))
    emit(conn,actor.id,project_id,'ai_proposal_requested',task['id'],
         {'job_id':str(job_id),'revision_id':str(revision_id),'input_digest':fingerprint})
    return {**task,'input_digest':fingerprint,'model':model}


def public_task(row):
    return {key:value for key,value in row.items() if key not in {'lease_digest','worker_id'}}


def expire(conn):
    # Suspect work retains its global slot. Never automatically requeue it.
    rows = conn.execute("""UPDATE queue_tasks SET status='UNKNOWN'
        WHERE status='RUNNING' AND heartbeat_at<=now()-interval '60 seconds' RETURNING *""").fetchall()
    for row in rows:
        emit(conn,row['created_by'],row['project_id'],'queue_unknown',row['id'],{'epoch':row['epoch']})


def claim(kind, worker_id, purpose='CONTROLLED_TEST'):
    if kind not in {'AI','HOP'}:
        raise ValueError('unsupported queue kind')
    if (purpose not in {'CONTROLLED_TEST','AI_PROPOSAL','P4_EXECUTION'}
            or purpose == 'AI_PROPOSAL' and kind != 'AI'
            or purpose == 'P4_EXECUTION' and
                (kind != 'HOP' or os.environ.get('ETL_AI_P4_QUEUE_BINDING') != 'enabled')):
        raise ValueError('unsupported queue purpose')
    with connect() as conn:
        control = lock_control(conn)
        expire(conn)
        if control['paused'] or conn.execute("SELECT 1 FROM queue_tasks WHERE kind=%s AND status IN ('RUNNING','UNKNOWN')", (kind,)).fetchone():
            return None
        # A bounded queue and control lock make eligibility/FIFO deterministic.
        rows = conn.execute('''SELECT t.* FROM queue_tasks t JOIN project_queue_limits q ON q.project_id=t.project_id
            WHERE t.kind=%s AND t.purpose=%s AND t.status='QUEUED' ORDER BY q.last_dispatch,t.sequence
            FOR UPDATE OF t SKIP LOCKED''', (kind,purpose)).fetchall()
        for row in rows:
            try:
                if purpose == 'AI_PROPOSAL':
                    authorize(conn,Actor(row['created_by']),row['project_id'],roles={'project_admin'})
                    environment = conn.execute('SELECT mode FROM environments WHERE project_id=%s AND id=%s',
                                               (row['project_id'],row['environment_id'])).fetchone()
                    if not environment or environment['mode'] != 'TRIAL':
                        raise DomainError(409,'AI_TRIAL_ONLY','AI 提案目前僅供隔離試用環境。')
                elif purpose == 'P4_EXECUTION':
                    run, _ = execution_runs.eligible(conn,row['project_id'],row['run_id'])
                    if (run['job_id'] != row['job_id'] or
                            run['revision_id'] != row['revision_id'] or
                            run['environment_id'] != row['environment_id'] or
                            run['connection_id'] != row['connection_id'] or
                            run['requested_by'] != row['created_by']):
                        raise DomainError(409,'RUN_SCOPE_MISMATCH','執行確認與佇列工作不一致。')
                else:
                    authorize_environment(conn,Actor(row['created_by']),row['project_id'],row['environment_id'],'execute')
                current = job(conn,row['project_id'],row['job_id'],lock=True)
                if current['head_revision_id'] != row['revision_id']:
                    raise DomainError(409,'STALE_REVISION','排隊修訂已過期。')
            except DomainError as error:
                conn.execute("UPDATE queue_tasks SET status='CANCELLED',finished_at=now(),reconciliation=%s WHERE id=%s", (error.code,row['id']))
                emit(conn,row['created_by'],row['project_id'],'queue_cancelled',row['id'],{'reason':error.code})
                continue
            raw = secrets.token_urlsafe(32)
            claimed = conn.execute("""UPDATE queue_tasks SET status='RUNNING',epoch=epoch+1,worker_id=%s,
                lease_digest=%s,heartbeat_at=now(),started_at=now() WHERE id=%s RETURNING *""",
                (worker_id,token_digest(raw),row['id'])).fetchone()
            sequence = conn.execute('UPDATE queue_control SET dispatch_sequence=dispatch_sequence+1 RETURNING dispatch_sequence').fetchone()['dispatch_sequence']
            conn.execute('UPDATE project_queue_limits SET last_dispatch=%s WHERE project_id=%s',(sequence,row['project_id']))
            proposal_input = None
            if purpose == 'AI_PROPOSAL':
                proposal_input = conn.execute('SELECT * FROM ai_proposal_inputs WHERE task_id=%s',
                                              (row['id'],)).fetchone()
                if not proposal_input or digest(proposal_input['snapshot']) != proposal_input['input_digest']:
                    raise RuntimeError('AI proposal input fingerprint mismatch')
                conn.execute('''INSERT INTO ai_proposal_attempts(task_id,epoch,worker_id,input_digest,model)
                    VALUES (%s,%s,%s,%s,%s)''',
                    (row['id'],claimed['epoch'],worker_id,proposal_input['input_digest'],proposal_input['model']))
            emit(conn,row['created_by'],row['project_id'],'queue_started',row['id'],{'epoch':claimed['epoch'],'kind':kind})
            result = {**public_task(claimed),'worker_id':worker_id,'lease_token':raw}
            if proposal_input:
                result['proposal_input'] = proposal_input['snapshot']
                result['input_digest'] = proposal_input['input_digest']
                result['model'] = proposal_input['model']
            return result
    return None


def worker_update(task_id, worker_id, epoch, lease_token, finish=False):
    rejection = None
    with connect() as conn:
        lock_control(conn)
        expire(conn)
        row = conn.execute('SELECT * FROM queue_tasks WHERE id=%s FOR UPDATE',(task_id,)).fetchone()
        if not row or row['status'] != 'RUNNING' or row['worker_id'] != worker_id or row['epoch'] != epoch or not secrets.compare_digest(row['lease_digest'],token_digest(lease_token)):
            rejection = 'WORKER_FENCED'
        elif finish and row['purpose'] != 'CONTROLLED_TEST':
            rejection = 'WORKER_PURPOSE_MISMATCH'
        elif finish:
            # Only this fixed synthetic result is executable in P1. Result and
            # terminal state commit together, fenced by epoch/token/status.
            result = {'controlled_test':True,'external_writes':False,'revision_id':str(row['revision_id'])}
            conn.execute('INSERT INTO controlled_results(task_id,epoch,result) VALUES (%s,%s,%s)',(task_id,epoch,Jsonb(result)))
            conn.execute("UPDATE queue_tasks SET status='SUCCEEDED',finished_at=now(),lease_digest=NULL WHERE id=%s",(task_id,))
            emit(conn,row['created_by'],row['project_id'],'queue_test_completed',task_id,result)
        else:
            conn.execute('UPDATE queue_tasks SET heartbeat_at=now() WHERE id=%s',(task_id,))
    # Commit UNKNOWN before returning stale-worker rejection.
    if rejection == 'WORKER_FENCED':
        raise DomainError(409,'WORKER_FENCED','工作已失聯或 lease 不符，拒絕回報。')
    if rejection:
        raise DomainError(409,rejection,'受控測試 worker 不能完成 AI 提案。')


def reconcile_test(conn, actor, project_id, task_id, reason):
    lock_control(conn)
    row = conn.execute('SELECT * FROM queue_tasks WHERE project_id=%s AND id=%s FOR UPDATE',(project_id,task_id)).fetchone()
    if not row:
        raise DomainError(404,'TASK_NOT_FOUND','找不到工作。')
    authorize_environment(conn,actor,project_id,row['environment_id'],'execute')
    if row['status'] != 'UNKNOWN' or row['purpose'] != 'CONTROLLED_TEST':
        raise DomainError(409,'RECONCILIATION_DENIED','只可核對失聯的受控測試工作。')
    # P1 worker can only write controlled_results in worker_update's locked
    # transaction. Fencing under the same lock proves no later write can win.
    if conn.execute('SELECT 1 FROM controlled_results WHERE task_id=%s',(task_id,)).fetchone():
        raise DomainError(409,'RESULT_REQUIRES_INVESTIGATION','已有結果，需保留現場調查。')
    conn.execute("UPDATE queue_tasks SET status='FAILED',epoch=epoch+1,lease_digest=NULL,finished_at=now(),reconciliation=%s WHERE id=%s",(reason,task_id))
    emit(conn,actor.id,project_id,'queue_test_reconciled',task_id,{'reason':reason,'result_absent':True,'fenced':True},recipients=[actor.id,row['created_by']])
    return {'status':'FAILED','automatic_replay':False}
