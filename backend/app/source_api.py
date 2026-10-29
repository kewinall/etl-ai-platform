from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import service, source_contracts
from app.access import Actor, authorize, current_actor
from app.contracts import DomainError
from app.db import connect
from app.source_contracts import ContractInput

router=APIRouter(prefix='/api/projects/{project_id}',tags=['sources'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]


class SourceRevisionView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    source_id: UUID
    number: int
    contract: ContractInput
    digest: str
    created_by: UUID
    created_at: datetime


class SourceView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    version: int
    head_revision_id: UUID
    contract: ContractInput
    digest: str
    created_by: UUID
    created_at: datetime


@router.post('/jobs/{job_id}/sources',status_code=201,response_model=SourceRevisionView)
def create_source(project_id: UUID,job_id: UUID,data: ContractInput,actor: Identity,key: Key=None):
    contract=data.model_dump()
    value,status=service.command(actor,project_id,key,
        {'operation':'create_source','job_id':str(job_id),'contract':contract},
        lambda c:source_contracts.create(c,actor,project_id,job_id,contract))
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.get('/jobs/{job_id}/sources',response_model=list[SourceView])
def sources(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        return conn.execute('''SELECT s.*,r.contract,r.digest FROM sources s JOIN source_revisions r ON r.id=s.head_revision_id
            WHERE s.project_id=%s AND s.job_id=%s ORDER BY s.created_at,s.id''',(project_id,job_id)).fetchall()


@router.get('/sources/{source_id}',response_model=SourceView)
def source(project_id: UUID,source_id: UUID,actor: Identity,response: Response):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row=source_contracts.get_source(conn,project_id,source_id)
        current=conn.execute('SELECT contract,digest FROM source_revisions WHERE id=%s',(row['head_revision_id'],)).fetchone()
        response.headers['ETag']=f'"{row["version"]}"'
        return {**row,**current}


@router.post('/sources/{source_id}/revisions',status_code=201,response_model=SourceRevisionView)
def save_source(project_id: UUID,source_id: UUID,data: ContractInput,actor: Identity,key: Key=None,
                if_match: Annotated[str | None,Header()]=None):
    contract=data.model_dump()
    value,status=service.command(actor,project_id,key,
        {'operation':'save_source','source_id':str(source_id),'if_match':if_match,'contract':contract},
        lambda c:source_contracts.save(c,actor,project_id,source_id,if_match,contract))
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.get('/sources/{source_id}/revisions',response_model=list[SourceRevisionView])
def revisions(project_id: UUID,source_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        source_contracts.get_source(conn,project_id,source_id)
        return conn.execute('SELECT * FROM source_revisions WHERE project_id=%s AND source_id=%s ORDER BY number DESC LIMIT 100',
                            (project_id,source_id)).fetchall()


@router.get('/sources/{source_id}/revisions/{revision_id}',response_model=SourceRevisionView)
def revision(project_id: UUID,source_id: UUID,revision_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row=conn.execute('SELECT * FROM source_revisions WHERE project_id=%s AND source_id=%s AND id=%s',
                         (project_id,source_id,revision_id)).fetchone()
        if not row:
            raise DomainError(404,'SOURCE_REVISION_NOT_FOUND','找不到此來源版本。')
        return row
