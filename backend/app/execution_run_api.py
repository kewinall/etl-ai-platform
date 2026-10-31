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


@router.post('',status_code=201)
def issue(project_id: UUID,job_id: UUID,data: IssueInput,actor: Identity,
          key: Key=None,etag: ETag=None):
    return service.control_command(actor,key,{
        'operation':'issue_trial_run','project_id':str(project_id),
        'job_id':str(job_id),'if_match':etag,**data.model_dump(mode='json')},
        lambda c: execution_runs.access(c,actor,project_id,job_id,data.approval_id),
        lambda c: execution_runs.issue(c,actor,project_id,job_id,
            data.approval_id,data.fingerprint,etag))


@router.get('/{run_id}')
def detail(project_id: UUID,job_id: UUID,run_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        row=conn.execute('''SELECT * FROM execution_runs
            WHERE project_id=%s AND job_id=%s AND id=%s''',
            (project_id,job_id,run_id)).fetchone()
        if not row:
            raise DomainError(404,'RUN_NOT_FOUND','找不到此作業的執行確認。')
        authorize_environment(conn,actor,project_id,row['environment_id'],'execute')
        grant=conn.execute('SELECT * FROM execution_grants WHERE run_id=%s',
                           (run_id,)).fetchone()
        if not grant:
            raise DomainError(409,'RUN_GRANT_UNAVAILABLE','執行授權紀錄不完整。')
        return execution_runs.public_run(row,grant)
