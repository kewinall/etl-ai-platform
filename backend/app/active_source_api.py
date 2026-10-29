from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app import active_sources, service, source_contracts
from app.access import Actor, authorize, current_actor
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}',tags=['active sources'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]
Batch=Annotated[str,Query(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]


@router.post('/sources/{source_id}/active-upload')
def select(project_id: UUID,source_id: UUID,data: active_sources.SelectionInput,actor: Identity,key: Key=None,
           if_match: Annotated[str | None,Header()]=None):
    payload=data.model_dump()
    value,status=service.command(actor,project_id,key,
        {'operation':'select_source_upload','source_id':str(source_id),'if_match':if_match,**payload},
        lambda c:active_sources.select(c,actor,project_id,source_id,payload,if_match))
    return JSONResponse(jsonable_encoder(value),status_code=status,headers={'ETag':f'"{value["version"]}"'})


@router.get('/sources/{source_id}/active-upload')
def selected(project_id: UUID,source_id: UUID,business_date: date,batch_code: Batch,actor: Identity,response: Response):
    with connect() as conn:
        authorize(conn,actor,project_id)
        source_contracts.get_source(conn,project_id,source_id)
        row=active_sources.current(conn,project_id,source_id,str(business_date),batch_code)
        response.headers['ETag']=f'"{row["version"] if row else 0}"'
        return row


@router.get('/sources/{source_id}/selection-history')
def history(project_id: UUID,source_id: UUID,business_date: date,batch_code: Batch,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        source_contracts.get_source(conn,project_id,source_id)
        return conn.execute('''SELECT h.* FROM source_selection_history h JOIN active_sources a ON a.id=h.selection_id
            WHERE a.project_id=%s AND a.source_id=%s AND a.business_date=%s AND a.batch_code=%s
            ORDER BY h.version DESC LIMIT 100''',(project_id,source_id,business_date,batch_code)).fetchall()


@router.get('/jobs/{job_id}/source-readiness')
def readiness(project_id: UUID,job_id: UUID,business_date: date,batch_code: Batch,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return active_sources.readiness(conn,project_id,job_id,str(business_date),batch_code)
