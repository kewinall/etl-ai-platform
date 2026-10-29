from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import evaluation_receipts, service
from app.access import authorize_data
from app.contracts import canonical
from app.db import connect
from app.testset_api import Identity

router=APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/evaluations',tags=['evaluations'])


class RunEvaluation(BaseModel):
    model_config=ConfigDict(extra='forbid')
    testset_revision_id: UUID
    environment_id: UUID
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')


@router.post('',status_code=201)
def run(project_id: UUID,job_id: UUID,data: RunEvaluation,actor: Identity,
        if_match: Annotated[str | None,Header()]=None,
        key: Annotated[str | None,Header(alias='Idempotency-Key')]=None):
    payload={'operation':'evaluate_samples','job_id':str(job_id),'if_match':if_match,**data.model_dump(mode='json')}
    value,status=service.command(actor,project_id,key,payload,
        lambda conn:evaluation_receipts.run(conn,actor,project_id,job_id,data.testset_revision_id,
            data.environment_id,data.fingerprint,if_match),roles={'reviewer'},data=True)
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.get('')
def history(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        return conn.execute('''SELECT id,testset_revision_id,environment_id,status,digest,created_by,created_at
            FROM evaluation_receipts WHERE project_id=%s AND job_id=%s ORDER BY created_at DESC,id DESC LIMIT 100''',
            (project_id,job_id)).fetchall()


@router.get('/{receipt_id}')
def detail(project_id: UUID,job_id: UUID,receipt_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        row=evaluation_receipts.get(conn,project_id,job_id,receipt_id)
        return {'receipt':row,'blocking_reasons':evaluation_receipts.blocking_reasons(conn,row)}


@router.get('/{receipt_id}/download')
def download(project_id: UUID,job_id: UUID,receipt_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        row=evaluation_receipts.get(conn,project_id,job_id,receipt_id)
        return Response(canonical(evaluation_receipts.document(row)),media_type='application/json',headers={
            'Content-Disposition':'attachment; filename="sample-evaluation.json"','ETag':f'"{row["digest"]}"'})
