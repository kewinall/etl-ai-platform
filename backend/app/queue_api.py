import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app import execution_runs, p4_reconciliation, queue, service
from app.access import Actor, authorize, authorize_environment, current_actor
from app.contracts import DomainError
from app.db import connect

router = APIRouter(prefix='/api/projects/{project_id}/queue')
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias='Idempotency-Key')]


class QueueInput(BaseModel):
    job_id: UUID
    revision_id: UUID
    environment_id: UUID
    kind: Literal['AI','HOP']
    purpose: Literal['CONTROLLED_TEST','EXECUTE']
    run_id: UUID | None = None

class ReconcileInput(BaseModel):
    reason: str = Field(min_length=10,max_length=2000)


class P4ReconciliationRequestInput(BaseModel):
    reason: str = Field(min_length=10, max_length=2000, pattern=r'\S')


class P4ReconciliationConfirmInput(BaseModel):
    proof_id: UUID
    proof_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    reason: str = Field(min_length=10, max_length=2000, pattern=r'\S')


@router.get('')
def tasks(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        rows = conn.execute('SELECT * FROM queue_tasks WHERE project_id=%s ORDER BY sequence DESC LIMIT 100',(project_id,)).fetchall()
        paused = conn.execute('SELECT paused FROM queue_control').fetchone()['paused']
        return {'paused':paused,'items':[queue.public_task(row) for row in rows],
                'capabilities':{'controlled_test':True,'ai':False,'hop':False,
                    'run_issue':not paused and os.environ.get('ETL_AI_P4_RUN_ISSUANCE')=='enabled',
                    'p4_queue_binding':not paused and os.environ.get('ETL_AI_P4_QUEUE_BINDING')=='enabled'}}


@router.post('',status_code=201)
def enqueue(project_id: UUID, data: QueueInput, actor: Identity, key: Key=None):
    def check(conn):
        # Keep the P4 command lock order aligned with claim: control -> Run -> job.
        if data.purpose == 'EXECUTE':
            queue.lock_control(conn)
        authorize_environment(conn,actor,project_id,data.environment_id,'execute')
        if (data.purpose == 'EXECUTE' and
                os.environ.get('ETL_AI_P4_QUEUE_BINDING') != 'enabled'):
            raise DomainError(409,'CAPABILITY_NOT_READY','P4 派工尚未開放。')
        if data.purpose == 'EXECUTE' and data.run_id is not None:
            run,_ = execution_runs.eligible(conn,project_id,data.run_id)
            if run['requested_by'] != actor.id:
                raise DomainError(403,'RUN_REQUESTER_REQUIRED','只有 Run 申請者可排入工作。')
    return service.control_command(actor,key,{'operation':'enqueue','project_id':str(project_id),
        **data.model_dump(mode='json',exclude_none=True)},
        check,
        lambda c: queue.enqueue(c,actor,project_id,data.job_id,data.revision_id,data.environment_id,
            data.kind,'P4_EXECUTION' if data.purpose == 'EXECUTE' else data.purpose,data.run_id))


@router.post('/{task_id}/reconcile-test')
def reconcile(project_id: UUID, task_id: UUID, data: ReconcileInput, actor: Identity, key: Key=None):
    def check(conn):
        authorize(conn,actor,project_id,roles={'operator'})
        row = conn.execute('SELECT environment_id FROM queue_tasks WHERE project_id=%s AND id=%s',
                           (project_id,task_id)).fetchone()
        if row:
            authorize_environment(conn,actor,project_id,row['environment_id'],'execute')
    return service.control_command(actor,key,{'operation':'reconcile_test','project_id':str(project_id),'task_id':str(task_id),**data.model_dump()},
        check,
        lambda c: queue.reconcile_test(c,actor,project_id,task_id,data.reason))


@router.get('/{task_id}/reconciliation-p4')
def p4_reconciliation_detail(project_id: UUID, task_id: UUID, actor: Identity):
    with connect() as conn:
        return p4_reconciliation.detail(conn, actor, project_id, task_id)


@router.post('/{task_id}/reconciliation-p4', status_code=201)
def request_p4_reconciliation(project_id: UUID, task_id: UUID,
                              data: P4ReconciliationRequestInput,
                              actor: Identity, key: Key=None):
    context = {}

    def check(conn):
        context['task'] = p4_reconciliation.access_request(
            conn, actor, project_id, task_id)

    return service.control_command(actor, key, {
        'operation': 'request_p4_reconciliation', 'project_id': str(project_id),
        'task_id': str(task_id), 'reason': data.reason}, check,
        lambda c: p4_reconciliation.request(c, actor, context['task'], data.reason))


@router.post('/{task_id}/reconciliation-p4/confirm')
def confirm_p4_reconciliation(project_id: UUID, task_id: UUID,
                              data: P4ReconciliationConfirmInput,
                              actor: Identity, key: Key=None):
    context = {}

    def check(conn):
        queue.lock_control(conn)
        queue.expire(conn)
        context['task'] = p4_reconciliation._task(
            conn, actor, project_id, task_id, lock=True)

    return service.control_command(actor, key, {
        'operation': 'confirm_p4_reconciliation', 'project_id': str(project_id),
        'task_id': str(task_id), **data.model_dump(mode='json')}, check,
        lambda c: p4_reconciliation.confirm_committed(
            c, actor, context['task'], data.proof_id,
            data.proof_digest, data.reason))
