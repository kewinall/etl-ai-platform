from copy import deepcopy
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app import uploads
from app.access import DATA_ROLES, Actor, authorize, authorize_data, current_actor
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}',tags=['source validation'])
Identity=Annotated[Actor,Depends(current_actor)]


@router.get('/uploads/{upload_id}/validation')
def validation(project_id: UUID,upload_id: UUID,actor: Identity,reveal: bool=False):
    with connect() as conn:
        roles=authorize(conn,actor,project_id)
        if reveal:
            authorize_data(conn,actor,project_id)
        upload=uploads.get(conn,project_id,upload_id)
        attempt=conn.execute('''SELECT id,epoch,status,error_code,started_at,heartbeat_at,finished_at FROM parser_attempts
            WHERE project_id=%s AND upload_id=%s ORDER BY epoch DESC LIMIT 1''',(project_id,upload_id)).fetchone()
        receipt=conn.execute('SELECT * FROM source_validations WHERE project_id=%s AND upload_id=%s',(project_id,upload_id)).fetchone()
        if receipt and not reveal:
            receipt=masked_receipt(receipt)
        return {'sample_view':'original' if reveal else 'masked','can_reveal':bool(roles & DATA_ROLES),
                'status':'UNKNOWN' if attempt and attempt['status']=='UNKNOWN' else upload['status'],
                'attempt':attempt,'receipt':receipt}


def masked_receipt(receipt):
    value=deepcopy(receipt)
    outcome=value.get('result') or {}
    parsed=outcome.get('result') or {}
    if 'preview' in parsed:
        parsed['preview']=[{key:'[遮蔽]' for key in row} for row in parsed['preview']]
    # Diagnostic values are not a second route to source contents.
    if 'details' in outcome:
        outcome['details']={key:item for key,item in outcome['details'].items()
                            if key in {'row','column','field','sheet'} and isinstance(item,(str,int))}
    return value
