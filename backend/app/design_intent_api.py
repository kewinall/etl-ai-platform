from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import design_intent, design_versions, service
from app.access import Actor, authorize, current_actor
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/design',tags=['design'])
Identity=Annotated[Actor,Depends(current_actor)]


class MetricChoice(BaseModel):
    model_config=ConfigDict(extra='forbid')
    rule_id: str = Field(min_length=1,max_length=64)
    output: str = Field(min_length=1,max_length=200)
    meaning: Literal['COUNT_ROWS','COUNT_NON_NULL','SUM','MIN','MAX']


class ConfirmIntent(BaseModel):
    model_config=ConfigDict(extra='forbid')
    design_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    confirmed: Literal[True]
    metrics: list[MetricChoice] = Field(max_length=100)


class IntentView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    design_revision_id: UUID
    design_digest: str
    intent: dict
    intent_digest: str
    confirmed_by: UUID
    created_at: datetime


@router.get('/intent')
def head(project_id: UUID,job_id: UUID,actor: Identity,response: Response):
    with connect() as conn:
        authorize(conn,actor,project_id)
        job=service.job(conn,project_id,job_id)
        response.headers['ETag']=f'"{job["design_version"]}"'
        if not job['head_design_id']:
            return {'design_revision_id':None,'design_digest':None,'version':job['design_version'],
                    'metrics':[],'confirmation':None}
        design=design_versions.get(conn,project_id,job_id,job['head_design_id'])
        return {'design_revision_id':design['id'],'design_digest':design['design_digest'],
                'version':job['design_version'],'metrics':design_intent.checklist(design['design']),
                'confirmation':design_intent.get(conn,project_id,job_id,design['id'])}


@router.post('/revisions/{revision_id}/intent',status_code=201,response_model=IntentView)
def confirm(project_id: UUID,job_id: UUID,revision_id: UUID,data: ConfirmIntent,actor: Identity,
            if_match: Annotated[str | None,Header()]=None,
            key: Annotated[str | None,Header(alias='Idempotency-Key')]=None):
    payload=data.model_dump(mode='json')
    value,status=service.command(actor,project_id,key,
        {'operation':'confirm_design_intent','job_id':str(job_id),'design_revision_id':str(revision_id),
         'if_match':if_match,**payload},
        lambda conn:design_intent.confirm(conn,actor,project_id,job_id,revision_id,if_match,payload))
    return JSONResponse(jsonable_encoder(value),status_code=status)
