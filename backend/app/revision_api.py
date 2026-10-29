from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app import service
from app.access import DATA_ROLES, Actor, authorize, current_actor
from app.contracts import DomainError
from app.db import connect

router = APIRouter(prefix='/api/projects/{project_id}')
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias='Idempotency-Key')]


class DraftInput(BaseModel):
    base_version: str = Field(min_length=1,max_length=64)
    spec: dict[str, Any]


def difference(before, after, path=''):
    if isinstance(before,dict) and isinstance(after,dict):
        result = []
        for key in sorted(set(before) | set(after)):
            pointer = path + '/' + key.replace('~','~0').replace('/','~1')
            if key not in before:
                result.append({'operation':'add','path':pointer,'after':after[key]})
            elif key not in after:
                result.append({'operation':'remove','path':pointer,'before':before[key]})
            else:
                result.extend(difference(before[key],after[key],pointer))
        return result
    if type(before) is not type(after) or before != after:
        return [{'operation':'replace','path':path,'before':before,'after':after}]
    return []


@router.get('/jobs/{job_id}/diff')
def revision_diff(project_id: UUID, job_id: UUID, before: UUID, after: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        rows = conn.execute('SELECT * FROM revisions WHERE project_id=%s AND job_id=%s AND id=ANY(%s)',
                            (project_id,job_id,[before,after])).fetchall()
        by_id = {r['id']:r for r in rows}
        if before not in by_id or after not in by_id:
            raise DomainError(404,'REVISION_NOT_FOUND','找不到此作業的修訂。')
        return {'before':by_id[before]['digest'],'after':by_id[after]['digest'],
                'changes':difference(by_id[before]['spec'],by_id[after]['spec'])}


@router.post('/jobs/{job_id}/drafts',status_code=201)
def create_draft(project_id: UUID, job_id: UUID, data: DraftInput, actor: Identity, key: Key=None):
    value, _ = service.command(actor,project_id,key,
        {'operation':'save_draft','job_id':str(job_id),**data.model_dump()},
        lambda c: (service.save_draft(c,actor,project_id,job_id,data.base_version,data.spec),201),
        data=data.spec.get('kind') == 'testset')
    return value


@router.get('/jobs/{job_id}/drafts')
def drafts(project_id: UUID, job_id: UUID, actor: Identity):
    with connect() as conn:
        roles=authorize(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        rows=conn.execute('''SELECT * FROM drafts WHERE project_id=%s AND job_id=%s AND user_id=%s
            ORDER BY created_at DESC,id LIMIT 100''',(project_id,job_id,actor.id)).fetchall()
        return rows if roles & DATA_ROLES else [row for row in rows if row['spec'].get('kind') != 'testset']


@router.get('/drafts/{draft_id}')
def draft(project_id: UUID, draft_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row = conn.execute('SELECT * FROM drafts WHERE project_id=%s AND id=%s AND user_id=%s',
                           (project_id,draft_id,actor.id)).fetchone()
        if not row or row['spec'].get('kind') == 'testset' and not (authorize(conn,actor,project_id) & DATA_ROLES):
            raise DomainError(404,'DRAFT_NOT_FOUND','找不到自己的草稿。')
        return row


@router.get('/audit')
def audit(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return conn.execute('SELECT * FROM audit_events WHERE project_id=%s ORDER BY created_at DESC,id LIMIT 100',
                            (project_id,)).fetchall()


@router.get('/notifications')
def notifications(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return conn.execute('''SELECT n.*,r.read_at FROM notifications n LEFT JOIN notification_reads r
            ON n.id=r.notification_id AND n.recipient_id=r.user_id
            WHERE n.project_id=%s AND n.recipient_id=%s ORDER BY n.created_at DESC,n.id LIMIT 100''',
            (project_id,actor.id)).fetchall()


@router.post('/notifications/{notification_id}/read')
def read_notification(project_id: UUID, notification_id: UUID, actor: Identity, key: Key=None):
    def action(conn):
        row = conn.execute('SELECT 1 FROM notifications WHERE project_id=%s AND id=%s AND recipient_id=%s',
                           (project_id,notification_id,actor.id)).fetchone()
        if not row:
            raise DomainError(404,'NOTIFICATION_NOT_FOUND','找不到自己的通知。')
        conn.execute('INSERT INTO notification_reads(notification_id,user_id) VALUES (%s,%s) ON CONFLICT DO NOTHING',
                     (notification_id,actor.id))
        return {'read':True}
    return service.control_command(actor,key,{'operation':'read_notification',
        'project_id':str(project_id),'notification_id':str(notification_id)},
        lambda c: authorize(c,actor,project_id),action)
