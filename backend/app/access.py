"""Authenticate each request and recheck authorization in the business transaction."""
import os
import secrets
from dataclasses import dataclass
from uuid import UUID

from fastapi import Request

from app.contracts import DomainError
from app.db import connect
from app.identity import origin_guard, token_digest


@dataclass(frozen=True)
class Actor:
    id: UUID
    auth_version: int | None = None
    session_digest: str | None = None


def current_actor(request: Request) -> Actor:
    if (os.environ.get('ETL_AI_MODE', 'production') != 'trial_http' and
            request.headers.get('x-forwarded-proto', request.url.scheme) != 'https'):
        raise DomainError(403, 'HTTPS_REQUIRED', '正式模式必須使用HTTPS。')
    raw = request.cookies.get('etl_session', '')
    if not raw:
        raise DomainError(401, 'LOGIN_REQUIRED', '請先登入。')
    fingerprint = token_digest(raw)
    with connect() as conn:
        row = conn.execute('''SELECT s.*,u.active,u.auth_version current_version,
            s.created_at > now()-interval '8 hours' absolute_valid,
            s.last_seen_at > now()-interval '30 minutes' idle_valid
            FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_digest=%s FOR SHARE OF u''',
            (fingerprint,)).fetchone()
        if not row or row['mode'] != os.environ.get('ETL_AI_MODE','production') or not row['active'] or row['revoked_at'] or not row['absolute_valid'] or not row['idle_valid'] or row['auth_version'] != row['current_version']:
            raise DomainError(401, 'SESSION_EXPIRED', '登入已失效，請重新登入。')
        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            binary = request.method=='PUT' and getattr(request.scope.get('route'),'path',None) in {
                '/api/projects/{project_id}/uploads/{upload_id}/chunks/{offset}',
                '/api/projects/{project_id}/intakes/{intake_id}/chunks/{offset}'}
            origin_guard(request,'application/octet-stream' if binary else 'application/json')
            csrf = request.headers.get('x-csrf-token', '')
            if not csrf or not secrets.compare_digest(token_digest(csrf), row['csrf_digest']):
                raise DomainError(403, 'CSRF_DENIED', '請重新載入頁面再操作。')
        conn.execute('UPDATE sessions SET last_seen_at=now() WHERE token_digest=%s AND revoked_at IS NULL', (fingerprint,))
        return Actor(row['user_id'], row['auth_version'], fingerprint)


def valid_actor(conn, actor):
    user = conn.execute('SELECT * FROM users WHERE id=%s FOR SHARE', (actor.id,)).fetchone()
    if not user or not user['active'] or (actor.auth_version is not None and actor.auth_version != user['auth_version']):
        raise DomainError(401, 'SESSION_EXPIRED', '登入已失效。')
    if actor.session_digest is not None:
        session = conn.execute('''SELECT 1 FROM sessions WHERE token_digest=%s AND user_id=%s
            AND revoked_at IS NULL AND created_at>now()-interval '8 hours'
            AND last_seen_at>now()-interval '30 minutes' FOR SHARE''',
            (actor.session_digest, actor.id)).fetchone()
        if not session:
            raise DomainError(401, 'SESSION_EXPIRED', '登入已失效。')
    return user


def require_admin(conn, actor):
    user = valid_actor(conn, actor)
    if not user['is_admin']:
        raise DomainError(403, 'ADMIN_REQUIRED', '需要平台管理員權限。')
    return user


def authorize(conn, actor: Actor, project_id: UUID, write=False, roles=None):
    user = valid_actor(conn, actor)
    row = conn.execute('SELECT roles FROM memberships WHERE project_id=%s AND user_id=%s FOR SHARE',
                       (project_id, actor.id)).fetchone()
    effective = set(row['roles']) & set(user['eligible_roles']) if row else set()
    required = set(roles or ({'editor', 'project_admin'} if write else set()))
    if not effective or (required and not effective & required):
        raise DomainError(403, 'PROJECT_ACCESS_DENIED', '沒有此專案的操作權限。')
    return effective


def authorize_environment(conn, actor, project_id, environment_id, action):
    if action not in {'review', 'execute'}:
        raise DomainError(422, 'ACTION_INVALID', '環境操作資格不正確。')
    authorize(conn, actor, project_id, roles={'reviewer'} if action == 'review' else {'operator'})
    row = conn.execute('''SELECT g.actions FROM environment_grants g
        WHERE project_id=%s AND environment_id=%s AND user_id=%s FOR SHARE''',
        (project_id, environment_id, actor.id)).fetchone()
    if not row or action not in row['actions']:
        raise DomainError(403, 'ENVIRONMENT_ACCESS_DENIED', '沒有此環境的操作權限。')


# Explicit project roles, intersected with current account eligibility on every request.
DATA_ROLES = {'data_reader', 'source_owner'}


def authorize_data(conn, actor, project_id):
    effective = authorize(conn, actor, project_id)
    if not effective & DATA_ROLES:
        raise DomainError(403, 'SOURCE_DATA_ACCESS_DENIED', '需要此專案的資料讀取或資料提供者資格。')
    return effective
