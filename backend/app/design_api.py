from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app import design_versions, service
from app.access import Actor, authorize, current_actor
from app.contracts import DomainError, canonical, digest
from app.db import connect
from app.design_contract import Design

router=APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/design',tags=['design'])
Identity=Annotated[Actor,Depends(current_actor)]


class SaveDesign(BaseModel):
    model_config=ConfigDict(extra='forbid')
    requirement_revision_id: UUID
    design: Design


class DesignView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    requirement_revision_id: UUID
    number: int
    design: Design
    design_digest: str
    static_preview: dict
    preview_digest: str
    created_by: UUID
    created_at: datetime


class DesignHead(BaseModel):
    version: int
    revision: DesignView | None
    blocking_reasons: list[str]


@router.get('',response_model=DesignHead)
def head(project_id: UUID,job_id: UUID,actor: Identity,response: Response):
    with connect() as conn:
        authorize(conn,actor,project_id)
        job=service.job(conn,project_id,job_id)
        row=design_versions.get(conn,project_id,job_id,job['head_design_id']) if job['head_design_id'] else None
        response.headers['ETag']=f'"{job["design_version"]}"'
        return {'version':job['design_version'],'revision':row,
                'blocking_reasons':design_versions.binding_status(conn,row) if row else ['DESIGN_NOT_DEFINED']}


@router.post('/revisions',status_code=201,response_model=DesignView)
def save(project_id: UUID,job_id: UUID,data: SaveDesign,actor: Identity,
         if_match: Annotated[str | None,Header()]=None,
         key: Annotated[str | None,Header(alias='Idempotency-Key')]=None):
    payload=data.model_dump(mode='json')
    value,status=service.command(actor,project_id,key,
        {'operation':'save_design','job_id':str(job_id),'if_match':if_match,**payload},
        lambda conn:design_versions.save(conn,actor,project_id,job_id,if_match,payload))
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.get('/revisions',response_model=list[DesignView])
def history(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        return conn.execute('SELECT * FROM design_revisions WHERE project_id=%s AND job_id=%s ORDER BY number DESC LIMIT 100',
                            (project_id,job_id)).fetchall()


@router.get('/revisions/{revision_id}',response_model=DesignView)
def revision(project_id: UUID,job_id: UUID,revision_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return design_versions.get(conn,project_id,job_id,revision_id)


@router.get('/revisions/{revision_id}/download')
def download(project_id: UUID,job_id: UUID,revision_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row=design_versions.get(conn,project_id,job_id,revision_id)
        if digest(row['design'])!=row['design_digest']:
            raise DomainError(409,'DESIGN_INTEGRITY','設計規格完整性待核對。')
        return Response(canonical(row['design']),media_type='application/json',headers={
            'Content-Disposition':'attachment; filename="design.json"','ETag':f'"{row["design_digest"]}"'})
