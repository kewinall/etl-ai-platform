"""Trial Run records; issuance stays disabled until P4 dispatch is ready."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app import execution_runs, service
from app.access import Actor, authorize_data, authorize_environment, current_actor
from app.contracts import DomainError
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/runs',
                 tags=['P4 trial runs'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]
ETag=Annotated[str | None,Header(alias='If-Match')]


class IssueInput(BaseModel):
    approval_id: UUID
    fingerprint: str = Field(pattern='^[0-9a-f]{64}$')


class RevokeInput(BaseModel):
    reason: str = Field(min_length=10,max_length=2000,pattern=r'\S')


@router.post('',status_code=201)
def issue(project_id: UUID,job_id: UUID,data: IssueInput,actor: Identity,
          key: Key=None,etag: ETag=None):
    return service.control_command(actor,key,{
        'operation':'issue_trial_run','project_id':str(project_id),
        'job_id':str(job_id),'if_match':etag,**data.model_dump(mode='json')},
        lambda c: execution_runs.access(c,actor,project_id,job_id,data.approval_id),
        lambda c: execution_runs.issue(c,actor,project_id,job_id,
            data.approval_id,data.fingerprint,etag))


@router.get('')
def history(project_id: UUID,job_id: UUID,environment_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        authorize_environment(conn,actor,project_id,environment_id,'execute')
        service.job(conn,project_id,job_id)
        rows=conn.execute('''SELECT * FROM execution_runs WHERE project_id=%s
            AND job_id=%s AND environment_id=%s ORDER BY created_at DESC,id DESC LIMIT 20''',
            (project_id,job_id,environment_id)).fetchall()
        result=[]
        for row in rows:
            grant=conn.execute('SELECT * FROM execution_grants WHERE run_id=%s',
                               (row['id'],)).fetchone()
            task=conn.execute('SELECT * FROM queue_tasks WHERE run_id=%s',
                              (row['id'],)).fetchone()
            if not grant:
                raise DomainError(409,'RUN_GRANT_UNAVAILABLE','執行授權紀錄不完整。')
            result.append(execution_runs.public_run(row,grant,task))
        return result


@router.get('/{run_id}')
def detail(project_id: UUID,job_id: UUID,run_id: UUID,actor: Identity):
    with connect() as conn:
        row=execution_runs.run_access(conn,actor,project_id,job_id,run_id)
        grant=conn.execute('SELECT * FROM execution_grants WHERE run_id=%s',
                           (run_id,)).fetchone()
        task=conn.execute('SELECT * FROM queue_tasks WHERE run_id=%s',
                          (run_id,)).fetchone()
        if not grant:
            raise DomainError(409,'RUN_GRANT_UNAVAILABLE','執行授權紀錄不完整。')
        return execution_runs.public_run(row,grant,task)


@router.post('/{run_id}/revoke')
def revoke(project_id: UUID,job_id: UUID,run_id: UUID,data: RevokeInput,
           actor: Identity,key: Key=None):
    def check(conn):
        conn.execute('SELECT 1 FROM queue_control WHERE singleton FOR UPDATE')
        run=execution_runs.run_access(conn,actor,project_id,job_id,run_id)
        if run['requested_by']!=actor.id:
            raise DomainError(403,'RUN_REQUESTER_REQUIRED','只有 Run 申請者可撤銷授權。')
    return service.control_command(actor,key,{
        'operation':'revoke_trial_run','project_id':str(project_id),
        'job_id':str(job_id),'run_id':str(run_id),**data.model_dump()},
        check,
        lambda c: execution_runs.revoke(c,actor,project_id,job_id,run_id,data.reason))
