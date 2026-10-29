from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool

from app import service, source_confirmations
from app.access import Actor, current_actor
from app.contracts import DomainError
from app.db import connect
from app.source_contracts import StrictInput

router=APIRouter(prefix='/api/projects/{project_id}',tags=['source confirmations'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]


class ConfirmInput(StrictInput):
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    acknowledged: StrictBool


@router.get('/uploads/{upload_id}/source-confirmation')
def context(project_id: UUID,upload_id: UUID,actor: Identity):
    with connect() as conn:
        return source_confirmations.context(conn,actor,project_id,upload_id)


@router.post('/uploads/{upload_id}/source-confirmation',status_code=201)
def confirm(project_id: UUID,upload_id: UUID,data: ConfirmInput,actor: Identity,key: Key=None):
    if not data.acknowledged:
        raise DomainError(422,'SOURCE_ACKNOWLEDGEMENT_REQUIRED','請先核對來源契約、原檔摘要與樣本政策。')
    value,status=service.command(actor,project_id,key,
        {'operation':'confirm_source','upload_id':str(upload_id),**data.model_dump()},
        lambda conn:source_confirmations.confirm(conn,actor,project_id,upload_id,data.fingerprint),
        roles={'source_owner'},data=True)
    return JSONResponse(jsonable_encoder(value),status_code=status)
