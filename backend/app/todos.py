from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import AwareDatetime, BaseModel, Field

from app.access import Actor, authorize, current_actor
from app.contracts import DomainError
from app.db import connect
from app.events import emit
from app.service import control_command

router = APIRouter(prefix='/api/projects/{project_id}/todos')
Identity = Annotated[Actor,Depends(current_actor)]
Key = Annotated[str | None,Header(alias='Idempotency-Key')]
ETag = Annotated[str | None,Header(alias='If-Match')]


class DueInput(BaseModel):
    due_at: AwareDatetime | None
    reason: str = Field(min_length=1,max_length=2000,pattern=r'\S')


def check_owner(conn,actor,project_id,item_id):
    roles = authorize(conn,actor,project_id)
    row = conn.execute('SELECT * FROM work_items WHERE project_id=%s AND id=%s',(project_id,item_id)).fetchone()
    if not row:
        raise DomainError(404,'TODO_NOT_FOUND','找不到待辦。')
    if actor.id not in {row['created_by'],row['returned_by']} and 'project_admin' not in roles:
        raise DomainError(403,'DUE_CHANGE_DENIED','僅送審者、退回者或專案管理者可修改期限。')


@router.get('')
def list_todos(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return conn.execute('''SELECT w.*,r.job_id,r.environment_id,r.stage,r.status,j.name job_name
            FROM work_items w JOIN review_items r ON r.id=w.review_id JOIN jobs j ON j.id=r.job_id
            WHERE w.project_id=%s ORDER BY w.closed_at NULLS FIRST,w.due_at NULLS LAST,w.created_at DESC LIMIT 100''',
            (project_id,)).fetchall()


@router.put('/{item_id}/due')
def change_due(project_id: UUID,item_id: UUID,data: DueInput,actor: Identity,key: Key=None,etag: ETag=None):
    def action(conn):
        row = conn.execute('SELECT * FROM work_items WHERE project_id=%s AND id=%s FOR UPDATE',(project_id,item_id)).fetchone()
        if etag is None:
            raise DomainError(428,'IF_MATCH_REQUIRED','修改期限必須附帶版本。')
        if row['closed_at'] or etag!=f'"{row["version"]}"':
            raise DomainError(409,'STALE_TODO','待辦已結束或版本已改變。')
        updated = conn.execute('UPDATE work_items SET due_at=%s,version=version+1 WHERE id=%s RETURNING *',(data.due_at,item_id)).fetchone()
        emit(conn,actor.id,project_id,'todo_due_changed',item_id,
             {'before':row['due_at'].isoformat() if row['due_at'] else None,
              'after':data.due_at.isoformat() if data.due_at else None,'reason':data.reason},recipients=[row['assigned_to']])
        return updated
    return control_command(actor,key,{'operation':'change_due','project_id':str(project_id),'item_id':str(item_id),'etag':etag,**data.model_dump(mode='json')},
                           lambda c:check_owner(c,actor,project_id,item_id),action)


def remind_once():
    with connect() as conn:
        row = conn.execute('''SELECT * FROM work_items WHERE closed_at IS NULL AND reminded_at IS NULL
            AND due_at<now() ORDER BY due_at,id LIMIT 1 FOR UPDATE SKIP LOCKED''').fetchone()
        if not row:
            return False
        emit(conn,row['created_by'],row['project_id'],'todo_overdue',row['id'],
             {'review_id':str(row['review_id']),'due_at':row['due_at'].isoformat()},recipients=[row['assigned_to']])
        conn.execute('UPDATE work_items SET reminded_at=now() WHERE id=%s',(row['id'],))
        return True
