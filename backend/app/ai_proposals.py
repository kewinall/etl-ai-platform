"""Fenced persistence for candidate AI proposals; no approval or execution authority."""
import secrets

from psycopg.types.json import Jsonb

from app.access import Actor, authorize
from app.ai_gateway import Proposal
from app.contracts import DomainError, canonical, digest
from app.db import connect
from app.events import emit
from app.identity import token_digest
from app.queue import expire, lock_control
from app.service import job

SAFE_FAILURES = frozenset({
    'MODEL_INPUT_INVALID', 'MODEL_INPUT_TOO_LARGE', 'MODEL_NOT_CONFIGURED',
    'DEDICATED_CODEX_HOME_REQUIRED', 'AI_PRIVATE_DIRECTORY_REQUIRED',
    'MODEL_TIMEOUT_POLICY', 'MODEL_TIMEOUT', 'MODEL_INVOCATION_FAILED',
    'MODEL_OUTPUT_LIMIT', 'MODEL_OUTPUT_INVALID',
    'MODEL_AUTH_REQUIRED', 'MODEL_QUOTA_REACHED',
})
USAGE_KEYS = frozenset({'input_tokens','cached_input_tokens','output_tokens','total_tokens'})


def _usage(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or not set(value) <= USAGE_KEYS
            or any(type(count) is not int or count < 0 or count > 1_000_000_000
                   for count in value.values())):
        raise DomainError(422,'MODEL_USAGE_INVALID','模型用量格式不正確。')
    return value


def _lease(conn, task_id, worker_id, epoch, lease_token):
    lock_control(conn)
    expire(conn)
    row = conn.execute('SELECT * FROM queue_tasks WHERE id=%s FOR UPDATE',(task_id,)).fetchone()
    if (not row or row['purpose'] != 'AI_PROPOSAL' or row['status'] != 'RUNNING'
            or row['worker_id'] != worker_id or row['epoch'] != epoch
            or not row['lease_digest'] or not secrets.compare_digest(row['lease_digest'],token_digest(lease_token))):
        return None
    return row


def finish(task_id, worker_id, epoch, lease_token, proposal, usage=None):
    """Persist one validated candidate and terminal task in one transaction."""
    if not isinstance(proposal, Proposal):
        raise DomainError(422,'MODEL_PROPOSAL_INVALID','模型提案格式不正確。')
    try:
        proposal = Proposal.model_validate(proposal.model_dump())
    except ValueError as error:
        raise DomainError(422,'MODEL_PROPOSAL_INVALID','模型提案格式不正確。') from error
    snapshot = proposal.model_dump(mode='json')
    if len(canonical(snapshot)) > 1_000_000:
        raise DomainError(422,'MODEL_OUTPUT_LIMIT','模型提案超過容量限制。')
    usage = _usage(usage)
    rejection = None
    result = None
    with connect() as conn:
        row = _lease(conn,task_id,worker_id,epoch,lease_token)
        if not row:
            rejection = 'WORKER_FENCED'
        else:
            input_row = conn.execute('SELECT * FROM ai_proposal_inputs WHERE task_id=%s',(task_id,)).fetchone()
            attempt = conn.execute('SELECT * FROM ai_proposal_attempts WHERE task_id=%s AND epoch=%s',
                                   (task_id,epoch)).fetchone()
            if (not input_row or not attempt or attempt['worker_id'] != worker_id
                    or attempt['input_digest'] != input_row['input_digest']
                    or attempt['model'] != input_row['model']
                    or digest(input_row['snapshot']) != input_row['input_digest']):
                raise RuntimeError('AI proposal attempt fingerprint mismatch')
            try:
                authorize(conn,Actor(row['created_by']),row['project_id'],roles={'project_admin'})
                environment = conn.execute('SELECT mode FROM environments WHERE project_id=%s AND id=%s',
                                           (row['project_id'],row['environment_id'])).fetchone()
                if not environment or environment['mode'] != 'TRIAL':
                    raise DomainError(409,'AI_TRIAL_ONLY','AI 提案目前僅供隔離試用環境。')
                current = job(conn,row['project_id'],row['job_id'],lock=True)
                if current['head_revision_id'] != row['revision_id']:
                    raise DomainError(409,'STALE_REVISION','提案需求版本已改變。')
            except DomainError as error:
                rejection = error.code
                conn.execute('''UPDATE queue_tasks SET status='CANCELLED',finished_at=now(),
                    lease_digest=NULL,reconciliation=%s WHERE id=%s''',(error.code,task_id))
                emit(conn,row['created_by'],row['project_id'],'ai_proposal_cancelled',task_id,
                     {'reason':error.code,'epoch':epoch})
            else:
                fingerprint = digest(snapshot)
                conn.execute('''INSERT INTO ai_proposal_results(task_id,epoch,input_digest,proposal_digest,proposal,usage)
                    VALUES (%s,%s,%s,%s,%s,%s)''',
                    (task_id,epoch,input_row['input_digest'],fingerprint,Jsonb(snapshot),
                     Jsonb(usage) if usage is not None else None))
                conn.execute("UPDATE queue_tasks SET status='SUCCEEDED',finished_at=now(),lease_digest=NULL WHERE id=%s",
                             (task_id,))
                emit(conn,row['created_by'],row['project_id'],'ai_proposal_created',task_id,
                     {'revision_id':str(row['revision_id']),'proposal_digest':fingerprint,'epoch':epoch})
                result = {'task_id':str(task_id),'status':'SUCCEEDED','proposal_digest':fingerprint,
                          'approval':False,'execution':False}
    if rejection == 'WORKER_FENCED':
        raise DomainError(409,rejection,'工作已失聯或 lease 不符，拒絕提案。')
    if rejection:
        raise DomainError(409,'AI_PROPOSAL_CANCELLED','資格或需求版本已變更，提案未保存。',reason=rejection)
    return result


def fail(task_id, worker_id, epoch, lease_token, code):
    """Only a confirmed stopped/reaped model process may release its slot."""
    if code not in SAFE_FAILURES:
        raise DomainError(409,'AI_FAILURE_UNCONFIRMED','模型程序停止狀態未確認，保留執行槽。')
    fenced = False
    with connect() as conn:
        row = _lease(conn,task_id,worker_id,epoch,lease_token)
        if not row:
            fenced = True
        else:
            conn.execute('INSERT INTO ai_proposal_failures(task_id,epoch,code) VALUES (%s,%s,%s)',
                         (task_id,epoch,code))
            status = ('PAUSED_AUTH_OR_QUOTA' if code in {'MODEL_AUTH_REQUIRED','MODEL_QUOTA_REACHED'}
                      else 'FAILED')
            conn.execute('''UPDATE queue_tasks SET status=%s,finished_at=now(),lease_digest=NULL
                WHERE id=%s''', (status,task_id))
            emit(conn,row['created_by'],row['project_id'],
                 'ai_proposal_paused' if status == 'PAUSED_AUTH_OR_QUOTA' else 'ai_proposal_failed',
                 task_id,{'code':code,'epoch':epoch})
    if fenced:
        raise DomainError(409,'WORKER_FENCED','工作已失聯或 lease 不符，拒絕回報。')
