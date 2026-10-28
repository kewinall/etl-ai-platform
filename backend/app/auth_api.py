import os
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field

from app.access import (
    Actor,
    authorize,
    authorize_environment,
    current_actor,
    require_admin,
    valid_actor,
)
from app.contracts import DomainError
from app.db import connect
from app.events import emit
from app.identity import (
    ROLES,
    audit,
    consume_identity_token,
    issue_token,
    login,
    origin_guard,
)
from app.service import control_command, credential_command

router = APIRouter(prefix='/api')
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias='Idempotency-Key')]
Username = Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[a-z0-9][a-z0-9_.-]*$')]


class LoginInput(BaseModel):
    username: Username
    password: str = Field(min_length=1, max_length=128)


class ActivateInput(LoginInput):
    token: str = Field(min_length=32, max_length=128)


class NewUser(BaseModel):
    username: Username
    person_id: UUID | None = None
    eligible_roles: list[str] = Field(default_factory=lambda: ['viewer'])
    is_admin: bool = False


class UserChange(BaseModel):
    active: bool
    eligible_roles: list[str]
    is_admin: bool


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    owner_id: UUID


class MemberInput(BaseModel):
    roles: list[str]


class EnvironmentInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mode: str = Field(pattern=r'^(TRIAL|PRODUCTION)$')


class EnvironmentGrant(BaseModel):
    actions: list[str]


def roles_check(roles):
    if not set(roles) <= ROLES or len(roles) != len(set(roles)):
        raise DomainError(422, 'ROLE_INVALID', '角色設定不正確。')


def user_view(row):
    return {k: row[k] for k in ['id', 'person_id', 'username', 'active', 'is_admin', 'eligible_roles']}


@router.post('/auth/login')
def sign_in(data: LoginInput, request: Request, response: Response):
    origin_guard(request)
    raw, csrf, user = login(data.username, data.password)
    secure = os.environ.get('ETL_AI_MODE', 'production') != 'trial_http'
    response.set_cookie('etl_session', raw, httponly=True, secure=secure, samesite='lax', max_age=28800)
    response.set_cookie('etl_csrf', csrf, httponly=False, secure=secure, samesite='strict', max_age=28800)
    return {'user': user, 'csrf_token': csrf, 'mode': 'TRIAL' if not secure else 'PRODUCTION'}


@router.post('/auth/activate')
def activate(data: ActivateInput, request: Request):
    origin_guard(request)
    return consume_identity_token(data.token, data.username, data.password)


@router.get('/auth/session')
def session(actor: Identity, request: Request):
    with connect() as conn:
        user = valid_actor(conn, actor)
        return {'user': user_view(user), 'csrf_token': request.cookies.get('etl_csrf', ''),
                'mode': 'TRIAL' if os.environ.get('ETL_AI_MODE') == 'trial_http' else 'PRODUCTION'}


@router.post('/auth/logout')
def logout(actor: Identity, response: Response):
    with connect() as conn:
        conn.execute('UPDATE sessions SET revoked_at=now() WHERE token_digest=%s', (actor.session_digest,))
        audit(conn, actor.id, actor.id, 'logout')
    response.delete_cookie('etl_session')
    response.delete_cookie('etl_csrf')
    return {'status': 'logged_out'}


@router.get('/admin/users')
def users(actor: Identity):
    with connect() as conn:
        require_admin(conn, actor)
        return [user_view(u) for u in conn.execute('SELECT * FROM users ORDER BY username LIMIT 100')]


@router.post('/admin/users', status_code=201)
def create_user(data: NewUser, actor: Identity, key: Key = None):
    roles_check(data.eligible_roles)
    def action(conn, raw):
        conn.execute('SELECT pg_advisory_xact_lock(59004002)')
        require_admin(conn, actor)
        if conn.execute('SELECT 1 FROM users WHERE username=%s', (data.username,)).fetchone():
            raise DomainError(409, 'USERNAME_EXISTS', '帳號已存在。')
        user_id = uuid4()
        row = conn.execute('''INSERT INTO users(id,person_id,username,is_admin,eligible_roles)
            VALUES (%s,%s,%s,%s,%s) RETURNING *''',
            (user_id, data.person_id or uuid4(), data.username, data.is_admin, data.eligible_roles)).fetchone()
        issue_token(conn, user_id, 'activation', raw)
        audit(conn, actor.id, user_id, 'user_created', {'roles': data.eligible_roles})
        return {'user': user_view(row)}

    return credential_command(actor,key,{"operation":"create_user",**data.model_dump(mode="json")},action,"activation_token")


@router.put('/admin/users/{user_id}')
def change_user(user_id: UUID, data: UserChange, actor: Identity, key: Key = None):
    roles_check(data.eligible_roles)
    def action(conn):
        conn.execute('SELECT pg_advisory_xact_lock(59004002)')
        require_admin(conn, actor)
        old = conn.execute('SELECT * FROM users WHERE id=%s FOR UPDATE', (user_id,)).fetchone()
        if not old:
            raise DomainError(404, 'USER_NOT_FOUND', '找不到帳號。')
        if (old['is_admin'] and old['active'] and (not data.active or not data.is_admin) and
                conn.execute('SELECT count(*) n FROM users WHERE active AND is_admin').fetchone()['n'] <= 1):
            raise DomainError(409, 'LAST_ADMIN', '必須保留至少一位啟用的管理員。')
        row = conn.execute('''UPDATE users SET active=%s,is_admin=%s,eligible_roles=%s,
            auth_version=auth_version+1 WHERE id=%s RETURNING *''',
            (data.active, data.is_admin, data.eligible_roles, user_id)).fetchone()
        conn.execute('UPDATE sessions SET revoked_at=now() WHERE user_id=%s', (user_id,))
        if not data.active:
            conn.execute('UPDATE identity_tokens SET consumed_at=now() WHERE user_id=%s', (user_id,))
        audit(conn, actor.id, user_id, 'user_changed', data.model_dump())
        return user_view(row)

    return control_command(actor,key,{"operation":"change_user","user_id":str(user_id),**data.model_dump()},lambda c: require_admin(c,actor),action)


@router.post('/admin/users/{user_id}/reset')
def reset(user_id: UUID, actor: Identity, key: Key = None):
    def action(conn, raw):
        conn.execute('SELECT pg_advisory_xact_lock(59004002)')
        require_admin(conn, actor)
        user = conn.execute('SELECT * FROM users WHERE id=%s AND active FOR UPDATE', (user_id,)).fetchone()
        if not user:
            raise DomainError(404, 'USER_NOT_FOUND', '找不到啟用帳號。')
        conn.execute('UPDATE users SET password_hash=NULL,auth_version=auth_version+1 WHERE id=%s', (user_id,))
        conn.execute('UPDATE sessions SET revoked_at=now() WHERE user_id=%s', (user_id,))
        issue_token(conn, user_id, 'reset', raw)
        audit(conn, actor.id, user_id, 'reset_issued')
        return {'username': user['username']}

    return credential_command(actor,key,{"operation":"reset","user_id":str(user_id)},action,"reset_token")


@router.post('/projects', status_code=201)
def create_project(data: ProjectInput, actor: Identity, key: Key = None):
    def action(conn):
        require_admin(conn, actor)
        owner = conn.execute('SELECT * FROM users WHERE id=%s AND active FOR SHARE', (data.owner_id,)).fetchone()
        if not owner or 'project_admin' not in owner['eligible_roles']:
            raise DomainError(422, 'OWNER_NOT_ELIGIBLE', '專案負責人尚未取得project_admin資格。')
        project_id = uuid4()
        row = conn.execute('INSERT INTO projects(id,name) VALUES (%s,%s) RETURNING *',
                           (project_id, data.name)).fetchone()
        conn.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['project_admin'])", (project_id, data.owner_id))
        audit(conn, actor.id, data.owner_id, 'project_created', {'project_id': str(project_id)})
        emit(conn,actor.id,project_id,'project_created',project_id,{'name':data.name},[data.owner_id])
        return row

    return control_command(actor,key,{"operation":"create_project",**data.model_dump(mode="json")},lambda c: require_admin(c,actor),action)


@router.get('/projects/{project_id}/members')
def members(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id, roles={'project_admin'})
        return conn.execute('''SELECT m.user_id,m.roles,u.username,u.eligible_roles FROM memberships m
            JOIN users u ON u.id=m.user_id WHERE project_id=%s ORDER BY u.username''', (project_id,)).fetchall()


@router.get('/projects/{project_id}/context')
def project_context(project_id: UUID, actor: Identity):
    with connect() as conn:
        roles = authorize(conn,actor,project_id)
        people = conn.execute('''SELECT m.user_id,u.username,m.roles,u.eligible_roles FROM memberships m
            JOIN users u ON u.id=m.user_id WHERE project_id=%s AND u.active ORDER BY u.username''',(project_id,)).fetchall()
        grants = conn.execute('SELECT environment_id,user_id,actions FROM environment_grants WHERE project_id=%s',
                              (project_id,)).fetchall()
        return {'roles':sorted(roles),'members':people,'grants':grants}


@router.get('/projects/{project_id}/member-candidates')
def member_candidates(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id,roles={'project_admin'})
        return conn.execute('''SELECT id user_id,username,eligible_roles FROM users
            WHERE active ORDER BY username LIMIT 100''').fetchall()


@router.put('/projects/{project_id}/members/{user_id}')
def set_member(project_id: UUID, user_id: UUID, data: MemberInput, actor: Identity, key: Key = None):
    roles_check(data.roles)
    def action(conn):
        authorize(conn, actor, project_id, roles={'project_admin'})
        user = conn.execute('SELECT * FROM users WHERE id=%s AND active FOR SHARE', (user_id,)).fetchone()
        if not user or not set(data.roles) <= set(user['eligible_roles']):
            raise DomainError(422, 'ROLE_NOT_ELIGIBLE', '成員尚未取得指定角色資格。')
        if data.roles:
            conn.execute('''INSERT INTO memberships VALUES (%s,%s,%s) ON CONFLICT(project_id,user_id)
                DO UPDATE SET roles=excluded.roles''', (project_id,user_id,data.roles))
        else:
            conn.execute('DELETE FROM memberships WHERE project_id=%s AND user_id=%s', (project_id,user_id))
        audit(conn, actor.id, user_id, 'membership_changed', {'project_id': str(project_id), 'roles': data.roles})
        emit(conn,actor.id,project_id,'membership_changed',user_id,{'user_id':str(user_id),'roles':data.roles})
        return {'roles': data.roles}

    return control_command(actor,key,{"operation":"set_member","project_id":str(project_id),"user_id":str(user_id),**data.model_dump()},lambda c: authorize(c,actor,project_id,roles={"project_admin"}),action)


@router.get('/projects/{project_id}/environments')
def environments(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        return conn.execute('SELECT * FROM environments WHERE project_id=%s ORDER BY name', (project_id,)).fetchall()


@router.post('/projects/{project_id}/environments', status_code=201)
def create_environment(project_id: UUID, data: EnvironmentInput, actor: Identity, key: Key = None):
    def action(conn):
        authorize(conn, actor, project_id, roles={'project_admin'})
        row = conn.execute('INSERT INTO environments(id,project_id,name,mode) VALUES (%s,%s,%s,%s) RETURNING *',
                           (uuid4(),project_id,data.name,data.mode)).fetchone()
        audit(conn, actor.id, actor.id, 'environment_created', {'environment_id': str(row['id'])})
        emit(conn,actor.id,project_id,'environment_created',row['id'],{'name':data.name,'mode':data.mode})
        return row

    return control_command(actor,key,{"operation":"create_environment","project_id":str(project_id),**data.model_dump()},lambda c: authorize(c,actor,project_id,roles={"project_admin"}),action)


@router.put('/projects/{project_id}/environments/{environment_id}/grants/{user_id}')
def environment_grant(project_id: UUID, environment_id: UUID, user_id: UUID,
                      data: EnvironmentGrant, actor: Identity, key: Key = None):
    if not set(data.actions) <= {'review','execute'}:
        raise DomainError(422, 'ACTION_INVALID', '環境操作資格不正確。')
    def action(conn):
        authorize(conn, actor, project_id, roles={'project_admin'})
        env = conn.execute('SELECT 1 FROM environments WHERE project_id=%s AND id=%s',
                           (project_id,environment_id)).fetchone()
        member = conn.execute('''SELECT m.roles,u.eligible_roles FROM memberships m JOIN users u ON u.id=m.user_id
            WHERE project_id=%s AND user_id=%s AND u.active FOR SHARE OF m,u''', (project_id,user_id)).fetchone()
        effective = set(member['roles']) & set(member['eligible_roles']) if member else set()
        if not env or not member:
            raise DomainError(404, 'ENVIRONMENT_OR_MEMBER_NOT_FOUND', '找不到環境或成員。')
        for action in data.actions:
            if not effective & ({'reviewer'} if action == 'review' else {'operator'}):
                raise DomainError(422, 'ACTION_NOT_ELIGIBLE', '成員尚未取得此操作角色。')
        conn.execute('''INSERT INTO environment_grants VALUES (%s,%s,%s,%s)
            ON CONFLICT(project_id,environment_id,user_id) DO UPDATE SET actions=excluded.actions''',
            (project_id,environment_id,user_id,data.actions))
        audit(conn,actor.id,user_id,'environment_grant_changed', {'environment_id':str(environment_id),'actions':data.actions})
        emit(conn,actor.id,project_id,'environment_grant_changed',environment_id,{'user_id':str(user_id),'actions':data.actions},[actor.id,user_id])
        return {'actions':data.actions}

    return control_command(actor,key,{"operation":"environment_grant","project_id":str(project_id),"environment_id":str(environment_id),"user_id":str(user_id),**data.model_dump()},lambda c: authorize(c,actor,project_id,roles={"project_admin"}),action)


@router.get('/projects/{project_id}/environments/{environment_id}/permissions/{action}')
def environment_permission(project_id: UUID, environment_id: UUID, action: str, actor: Identity):
    with connect() as conn:
        authorize_environment(conn,actor,project_id,environment_id,action)
        return {'allowed': True}
