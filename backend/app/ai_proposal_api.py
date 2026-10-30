"""Project-scoped synthetic AI suggestions; candidates never grant approval or execution."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field

from app import queue, service
from app.access import Actor, authorize, current_actor
from app.ai_gateway import (
    GatewayError,
    Proposal,
    ProposalInput,
    SourceSummary,
    build_prompt,
)
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit

router = APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/ai-proposals',
                   tags=['ai-proposals'])
Identity = Annotated[Actor, Depends(current_actor)]
MODEL = 'gpt-6.1-sol'
MANUAL_RETRYABLE = frozenset({
    'MODEL_AUTH_REQUIRED', 'MODEL_NOT_CONFIGURED', 'DEDICATED_CODEX_HOME_REQUIRED',
    'AI_PRIVATE_DIRECTORY_REQUIRED', 'MODEL_TIMEOUT', 'MODEL_INVOCATION_FAILED',
    'MODEL_QUOTA_REACHED',
    'MODEL_OUTPUT_INVALID',
})


class RequestProposal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision_id: UUID
    environment_id: UUID
    synthetic_confirmed: Literal[True]
    sources: list[SourceSummary] = Field(min_length=1, max_length=2)



class RequestReceipt(BaseModel):
    id: UUID
    revision_id: UUID
    environment_id: UUID
    status: Literal['QUEUED']
    input_digest: str
    model: str


class RetryInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reason: str = Field(min_length=10, max_length=500, pattern=r'\S')
    acknowledge_possible_usage: Literal[True]


class RetryReceipt(RequestReceipt):
    retry_of: UUID
    retry_generation: int


class ProposalSummary(BaseModel):
    id: UUID
    revision_id: UUID
    status: str
    created_at: datetime
    finished_at: datetime | None
    model: str
    input_digest: str
    proposal_digest: str | None
    summary: str | None
    usage: dict[str, int] | None
    failure_code: str | None
    retry_of: UUID | None
    retry_generation: int
    blocking_reasons: list[str]
    approval: Literal[False]
    execution: Literal[False]


class ProposalDetail(ProposalSummary):
    project_id: UUID
    job_id: UUID
    environment_id: UUID
    created_by: UUID
    epoch: int
    started_at: datetime | None
    reconciliation: str | None
    snapshot: ProposalInput
    proposal: Proposal | None


class UsageSummary(BaseModel):
    requests: int
    succeeded: int
    failed: int
    paused_auth_or_quota: int
    unknown: int
    reported_usage: int
    unreported_usage: int
    attempts: int
    token_totals: dict[str, int | None]


def _request(conn, actor, project_id, job_id, data, if_match):
    # Keep the queue-control -> job lock order shared with claim and revision saves.
    queue.lock_control(conn)
    job = service.job(conn, project_id, job_id, lock=True)
    if if_match is None:
        raise DomainError(428, 'IF_MATCH_REQUIRED', '送出 AI 提案必須附帶目前需求版本。')
    if if_match != f'"{job["version"]}"' or job['head_revision_id'] != data.revision_id:
        raise DomainError(409, 'AI_REVISION_CHANGED', '需求版本已改變，請重新確認送出內容。')
    revision = conn.execute('''SELECT digest,spec FROM revisions
        WHERE project_id=%s AND job_id=%s AND id=%s''',
        (project_id, job_id, data.revision_id)).fetchone()
    if not revision:
        raise DomainError(404, 'REVISION_NOT_FOUND', '找不到此作業的需求修訂。')
    if revision['spec'].get('ai_data_policy') != 'SYNTHETIC' or any(
            not source.name.startswith('synthetic_') for source in data.sources):
        raise DomainError(409, 'AI_SYNTHETIC_ONLY',
                          '目前僅接受標記為合成資料的需求修訂與來源。')
    text = revision['spec'].get('requirements')
    if not isinstance(text, str) or not text.strip() or len(text) > 20_000:
        raise DomainError(409, 'AI_REQUIREMENTS_NOT_READY',
                          '請先在目前需求修訂保存文字需求，再請 AI 分析。')
    request = ProposalInput(version='p3-proposal-input-v1', data_policy='SYNTHETIC',
                            revision_digest=revision['digest'], requirements_text=text.strip(),
                            sources=data.sources)
    try:
        build_prompt(request)
    except GatewayError as error:
        raise DomainError(413, error.code, 'AI 提案輸入超過受控模型上限。') from error
    return queue.enqueue_proposal(conn, actor, project_id, job_id, data.revision_id,
                                  data.environment_id, request, MODEL), 201


@router.post('', status_code=201, response_model=RequestReceipt)
def submit(project_id: UUID, job_id: UUID, data: RequestProposal, actor: Identity,
           if_match: Annotated[str | None, Header()]=None,
           key: Annotated[str | None, Header(alias='Idempotency-Key')]=None):
    payload = {'operation':'request_ai_proposal','job_id':str(job_id),
               'if_match':if_match, **data.model_dump(mode='json')}
    value, _ = service.command(actor, project_id, key, payload,
        lambda conn: _request(conn, actor, project_id, job_id, data, if_match),
        roles={'project_admin'})
    return value


def _retry(conn, actor, project_id, job_id, task_id, data, if_match):
    queue.lock_control(conn)
    current = service.job(conn, project_id, job_id, lock=True)
    if if_match is None:
        raise DomainError(428, 'IF_MATCH_REQUIRED', '重試 AI 提案必須附帶目前需求版本。')
    if if_match != f'"{current["version"]}"':
        raise DomainError(409, 'AI_REVISION_CHANGED', '需求版本已改變，請重新核對。')
    previous = conn.execute('''SELECT q.status,q.revision_id,q.environment_id,
        i.input_digest,i.model,i.snapshot,i.retry_generation,f.code failure_code
        FROM queue_tasks q JOIN ai_proposal_inputs i ON i.task_id=q.id
        LEFT JOIN ai_proposal_failures f ON f.task_id=q.id
        WHERE q.project_id=%s AND q.job_id=%s AND q.id=%s AND q.purpose='AI_PROPOSAL'
        FOR UPDATE OF q''', (project_id, job_id, task_id)).fetchone()
    if not previous:
        raise DomainError(404, 'AI_PROPOSAL_NOT_FOUND', '找不到此作業的 AI 提案。')
    if previous['status'] not in {'FAILED','PAUSED_AUTH_OR_QUOTA'} or previous['failure_code'] not in MANUAL_RETRYABLE:
        raise DomainError(409, 'AI_RETRY_DENIED', '只有已確認結束且可人工重試的失敗提案能重新排隊。')
    if previous['retry_generation'] >= 2:
        raise DomainError(409, 'AI_RETRY_LIMIT', '此提案已達兩次重試上限。')
    if conn.execute('SELECT 1 FROM ai_proposal_inputs WHERE retry_of=%s', (task_id,)).fetchone():
        raise DomainError(409, 'AI_RETRY_ALREADY_CREATED', '此失敗提案已有後續重試工作。')
    if previous['revision_id'] != current['head_revision_id']:
        raise DomainError(409, 'AI_REVISION_CHANGED', '需求版本已改變，請重新送出提案。')
    if digest(previous['snapshot']) != previous['input_digest'] or previous['model'] != MODEL:
        raise DomainError(409, 'AI_PROPOSAL_INTEGRITY', '原提案輸入或模型版本待核對。')
    request = ProposalInput.model_validate(previous['snapshot'])
    task = queue.enqueue_proposal(conn, actor, project_id, job_id, previous['revision_id'],
        previous['environment_id'], request, previous['model'], task_id,
        previous['retry_generation'] + 1)
    emit(conn, actor.id, project_id, 'ai_proposal_retry_requested', task['id'],
         {'retry_of':str(task_id), 'retry_generation':previous['retry_generation'] + 1,
          'reason':data.reason, 'possible_usage_acknowledged':True})
    return {**task, 'retry_of':task_id,
            'retry_generation':previous['retry_generation'] + 1}, 201


@router.post('/{task_id}/retry', status_code=201, response_model=RetryReceipt)
def retry(project_id: UUID, job_id: UUID, task_id: UUID, data: RetryInput, actor: Identity,
          if_match: Annotated[str | None, Header()]=None,
          key: Annotated[str | None, Header(alias='Idempotency-Key')]=None):
    payload = {'operation':'retry_ai_proposal','job_id':str(job_id),'task_id':str(task_id),
               'if_match':if_match, **data.model_dump()}
    value, _ = service.command(actor, project_id, key, payload,
        lambda conn: _retry(conn, actor, project_id, job_id, task_id, data, if_match),
        roles={'project_admin'})
    return value


def _detail(conn, project_id, job_id, task_id):
    row = conn.execute('''SELECT q.id,q.project_id,q.job_id,q.revision_id,q.environment_id,
        q.created_by,q.status,q.epoch,q.created_at,q.started_at,q.finished_at,q.reconciliation,
        i.input_digest,i.model,i.snapshot,i.retry_of,i.retry_generation,
        r.proposal_digest,r.proposal,r.usage,
        r.proposal->>'summary' summary,f.code failure_code
        FROM queue_tasks q JOIN ai_proposal_inputs i ON i.task_id=q.id
        LEFT JOIN ai_proposal_results r ON r.task_id=q.id
        LEFT JOIN ai_proposal_failures f ON f.task_id=q.id
        WHERE q.project_id=%s AND q.job_id=%s AND q.id=%s AND q.purpose='AI_PROPOSAL' ''',
        (project_id, job_id, task_id)).fetchone()
    if not row:
        raise DomainError(404, 'AI_PROPOSAL_NOT_FOUND', '找不到此作業的 AI 提案。')
    if digest(row['snapshot']) != row['input_digest'] or (row['proposal'] is not None
            and digest(row['proposal']) != row['proposal_digest']):
        raise DomainError(409, 'AI_PROPOSAL_INTEGRITY', '提案完整性待核對。')
    current = service.job(conn, project_id, job_id)
    reasons = []
    if row['revision_id'] != current['head_revision_id']:
        reasons.append('REVISION_CHANGED')
    if row['status'] == 'UNKNOWN':
        reasons.append('RECONCILIATION_REQUIRED')
    if row['failure_code']:
        reasons.append(row['failure_code'])
    return {**row, 'blocking_reasons':reasons, 'approval':False, 'execution':False}


@router.get('', response_model=list[ProposalSummary])
def history(project_id: UUID, job_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        current = service.job(conn, project_id, job_id)['head_revision_id']
        rows = conn.execute('''SELECT q.id,q.revision_id,q.status,q.created_at,q.finished_at,
            i.model,i.input_digest,i.retry_of,i.retry_generation,
            r.proposal_digest,r.proposal->>'summary' summary,
            r.usage,f.code failure_code FROM queue_tasks q
            JOIN ai_proposal_inputs i ON i.task_id=q.id
            LEFT JOIN ai_proposal_results r ON r.task_id=q.id
            LEFT JOIN ai_proposal_failures f ON f.task_id=q.id
            WHERE q.project_id=%s AND q.job_id=%s AND q.purpose='AI_PROPOSAL'
            ORDER BY q.sequence DESC LIMIT 100''', (project_id, job_id)).fetchall()
        return [{**row, 'blocking_reasons':
                 (['REVISION_CHANGED'] if row['revision_id'] != current else [])
                 + (['RECONCILIATION_REQUIRED'] if row['status'] == 'UNKNOWN' else [])
                 + ([row['failure_code']] if row['failure_code'] else []),
                 'approval':False, 'execution':False} for row in rows]


@router.get('/usage', response_model=UsageSummary)
def usage(project_id: UUID, job_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id, roles={'project_admin'})
        service.job(conn, project_id, job_id)
        row = conn.execute('''SELECT count(*) requests,
            count(*) FILTER (WHERE q.status='SUCCEEDED') succeeded,
            count(*) FILTER (WHERE q.status='FAILED') failed,
            count(*) FILTER (WHERE q.status='PAUSED_AUTH_OR_QUOTA') paused_auth_or_quota,
            count(*) FILTER (WHERE q.status='UNKNOWN') unknown,
            count(*) FILTER (WHERE r.usage IS NOT NULL) reported_usage,
            count(*) FILTER (WHERE r.usage IS NULL) unreported_usage,
            coalesce(sum(q.epoch),0) attempts,
            sum((r.usage->>'input_tokens')::bigint) input_tokens,
            sum((r.usage->>'cached_input_tokens')::bigint) cached_input_tokens,
            sum((r.usage->>'output_tokens')::bigint) output_tokens,
            sum((r.usage->>'total_tokens')::bigint) total_tokens
            FROM queue_tasks q JOIN ai_proposal_inputs i ON i.task_id=q.id
            LEFT JOIN ai_proposal_results r ON r.task_id=q.id
            WHERE q.project_id=%s AND q.job_id=%s AND q.purpose='AI_PROPOSAL' ''',
            (project_id, job_id)).fetchone()
        return {**row, 'token_totals':{name:row[name] for name in (
            'input_tokens','cached_input_tokens','output_tokens','total_tokens')}}


@router.get('/{task_id}', response_model=ProposalDetail)
def detail(project_id: UUID, job_id: UUID, task_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        service.job(conn, project_id, job_id)
        return _detail(conn, project_id, job_id, task_id)
