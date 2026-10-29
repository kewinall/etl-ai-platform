from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app import uploads
from app.access import Actor, authorize, current_actor
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}',tags=['source validation'])
Identity=Annotated[Actor,Depends(current_actor)]


@router.get('/uploads/{upload_id}/validation')
def validation(project_id: UUID,upload_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        upload=uploads.get(conn,project_id,upload_id)
        attempt=conn.execute('''SELECT id,epoch,status,error_code,started_at,heartbeat_at,finished_at FROM parser_attempts
            WHERE project_id=%s AND upload_id=%s ORDER BY epoch DESC LIMIT 1''',(project_id,upload_id)).fetchone()
        receipt=conn.execute('SELECT * FROM source_validations WHERE project_id=%s AND upload_id=%s',(project_id,upload_id)).fetchone()
        return {'status':'UNKNOWN' if attempt and attempt['status']=='UNKNOWN' else upload['status'],
                'attempt':attempt,'receipt':receipt}
