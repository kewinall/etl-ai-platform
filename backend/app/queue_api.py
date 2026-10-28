from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app import queue, service
from app.access import Actor, authorize, authorize_environment, current_actor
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


class ReconcileInput(BaseModel):
    reason: str = Field(min_length=10,max_length=2000)


@router.get('')
def tasks(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        rows = conn.execute('SELECT * FROM queue_tasks WHERE project_id=%s ORDER BY sequence DESC LIMIT 100',(project_id,)).fetchall()
        paused = conn.execute('SELECT paused FROM queue_control').fetchone()['paused']
        return {'paused':paused,'items':[queue.public_task(row) for row in rows],
                'capabilities':{'controlled_test':True,'ai':False,'hop':False}}


@router.post('',status_code=201)
def enqueue(project_id: UUID, data: QueueInput, actor: Identity, key: Key=None):
    return service.control_command(actor,key,{'operation':'enqueue','project_id':str(project_id),**data.model_dump(mode='json')},
        lambda c: authorize_environment(c,actor,project_id,data.environment_id,'execute'),
        lambda c: queue.enqueue(c,actor,project_id,data.job_id,data.revision_id,data.environment_id,data.kind,data.purpose))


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
