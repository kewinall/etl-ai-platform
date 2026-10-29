from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app import design_versions, service, testsets
from app.access import Actor, authorize_data, current_actor
from app.contracts import DomainError, canonical, digest
from app.db import connect
from app.testset_contract import TestPlan

router=APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/testset',tags=['testset'])
Identity=Annotated[Actor,Depends(current_actor)]


class SaveTestset(BaseModel):
    model_config=ConfigDict(extra='forbid')
    design_revision_id: UUID
    plan: TestPlan
    change_reason: str | None = Field(default=None,max_length=1000)


class TestsetView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    design_revision_id: UUID
    number: int
    plan: TestPlan
    digest: str
    created_by: UUID
    created_at: datetime
    change_reason: str | None = None


class ExpectedImport(BaseModel):
    model_config=ConfigDict(extra='forbid')
    design_revision_id: UUID
    filename: str = Field(min_length=1,max_length=200,pattern=r'^[-\w .]+\.csv$')
    content: str = Field(max_length=1048576)


class TestsetHead(BaseModel):
    version: int
    revision: TestsetView | None
    blocking_reasons: list[str]


@router.get('',response_model=TestsetHead)
def head(project_id: UUID,job_id: UUID,actor: Identity,response: Response):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        job=service.job(conn,project_id,job_id)
        row=testsets.get(conn,project_id,job_id,job['head_testset_id']) if job['head_testset_id'] else None
        response.headers['ETag']=f'"{job["testset_version"]}"'
        return {'version':job['testset_version'],'revision':row,
                'blocking_reasons':testsets.binding_reasons(conn,row) if row else ['TESTSET_NOT_DEFINED']}


@router.post('/revisions',status_code=201,response_model=TestsetView)
def save(project_id: UUID,job_id: UUID,data: SaveTestset,actor: Identity,
         if_match: Annotated[str | None,Header()]=None,
         key: Annotated[str | None,Header(alias='Idempotency-Key')]=None):
    payload=data.model_dump(mode='json')
    value,status=service.command(actor,project_id,key,
        {'operation':'save_testset','job_id':str(job_id),'if_match':if_match,**payload},
        lambda conn:testsets.save(conn,actor,project_id,job_id,if_match,payload),data=True)
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.post('/expected-import-preview')
def expected_import_preview(project_id: UUID,job_id: UUID,data: ExpectedImport,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        job=service.job(conn,project_id,job_id)
        design=design_versions.get(conn,project_id,job_id,data.design_revision_id)
        if job['head_design_id']!=design['id'] or design_versions.binding_status(conn,design):
            raise DomainError(409,'TESTSET_DESIGN_CHANGED','設計或來源已改變，請重新匯入預期答案。')
        return testsets.import_expected_csv(design,data.content)


@router.get('/revisions',response_model=list[TestsetView])
def history(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        return conn.execute('SELECT * FROM testset_revisions WHERE project_id=%s AND job_id=%s ORDER BY number DESC LIMIT 100',
                            (project_id,job_id)).fetchall()


@router.get('/revisions/{revision_id}',response_model=TestsetView)
def revision(project_id: UUID,job_id: UUID,revision_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        return testsets.get(conn,project_id,job_id,revision_id)


@router.get('/revisions/{revision_id}/download')
def download(project_id: UUID,job_id: UUID,revision_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        row=testsets.get(conn,project_id,job_id,revision_id)
        if digest(row['plan'])!=row['digest']:
            raise DomainError(409,'TESTSET_INTEGRITY','測試集完整性待核對。')
        return Response(canonical(row['plan']),media_type='application/json',headers={
            'Content-Disposition':'attachment; filename="testset.json"','ETag':f'"{row["digest"]}"'})


class ConfirmOracle(BaseModel):
    model_config=ConfigDict(extra='forbid')
    environment_id: UUID
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    acknowledged: StrictBool


@router.get('/revisions/{revision_id}/confirmation-context')
def confirmation_context(project_id: UUID,job_id: UUID,revision_id: UUID,environment_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        return testsets.context(conn,project_id,job_id,revision_id,environment_id)


@router.post('/revisions/{revision_id}/confirm',status_code=201)
def confirm(project_id: UUID,job_id: UUID,revision_id: UUID,data: ConfirmOracle,actor: Identity,
            if_match: Annotated[str | None,Header()]=None,
            key: Annotated[str | None,Header(alias='Idempotency-Key')]=None):
    if not data.acknowledged:
        raise DomainError(422,'ORACLE_ACK_REQUIRED','請明確確認已核對預期答案。')
    payload={'operation':'confirm_oracle','job_id':str(job_id),'revision_id':str(revision_id),
             'if_match':if_match,**data.model_dump(mode='json')}
    value,status=service.command(actor,project_id,key,payload,
        lambda conn:testsets.confirm(conn,actor,project_id,job_id,revision_id,
            data.environment_id,data.fingerprint,if_match),roles={'reviewer'},data=True)
    return JSONResponse(jsonable_encoder(value),status_code=status)
