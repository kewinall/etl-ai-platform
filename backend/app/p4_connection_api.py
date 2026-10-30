"""Project-scoped Vertica connection references; no credentials or network calls."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app import service
from app.access import Actor, authorize, authorize_environment, current_actor
from app.contracts import DomainError
from app.db import connect
from app.design_contract import NodeId
from app.events import emit
from app.source_contracts import StrictInput

router = APIRouter(prefix='/api/projects/{project_id}/environments/{environment_id}/connections',
                   tags=['P4 connections'])
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias='Idempotency-Key')]
PROBE_IMAGE_DIGEST = 'sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4'


class ConnectionInput(StrictInput):
    connection_ref: NodeId
    database_name: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')


class ConnectionView(BaseModel):
    id: UUID
    project_id: UUID
    environment_id: UUID
    connection_ref: NodeId
    engine: Literal['VERTICA']
    endpoint_host: Literal['vertica-lab']
    endpoint_port: Literal[5433]
    database_name: str
    credential_state: Literal['UNPROVISIONED', 'ACTIVE', 'REVOKED']
    verified_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


def safe_view(row):
    return {key: row[key] for key in ('id', 'project_id', 'environment_id',
            'connection_ref', 'engine', 'endpoint_host', 'endpoint_port',
            'database_name', 'credential_state', 'verified_at', 'version',
            'created_at', 'updated_at')}


def environment(conn, project_id, environment_id):
    row = conn.execute('''SELECT id,mode FROM environments
        WHERE project_id=%s AND id=%s FOR SHARE''',
        (project_id, environment_id)).fetchone()
    if not row:
        raise DomainError(404, 'ENVIRONMENT_NOT_FOUND', '找不到此專案環境。')
    return row


def view_access(conn, actor, project_id, environment_id):
    roles = authorize(conn, actor, project_id)
    if 'project_admin' not in roles:
        authorize_environment(conn, actor, project_id, environment_id, 'execute')
    environment(conn, project_id, environment_id)


@router.get('', response_model=list[ConnectionView])
def list_connections(project_id: UUID, environment_id: UUID, actor: Identity):
    with connect() as conn:
        view_access(conn, actor, project_id, environment_id)
        rows = conn.execute('''SELECT * FROM environment_connections
            WHERE project_id=%s AND environment_id=%s ORDER BY connection_ref LIMIT 100''',
            (project_id, environment_id)).fetchall()
        return [safe_view(row) for row in rows]


@router.post('', status_code=201, response_model=ConnectionView)
def register_connection(project_id: UUID, environment_id: UUID,
                        data: ConnectionInput, actor: Identity, key: Key = None):
    def action(conn):
        env = environment(conn, project_id, environment_id)
        if env['mode'] != 'TRIAL':
            raise DomainError(409, 'PRODUCTION_CONNECTION_NOT_READY',
                              '正式連線尚未完成 HTTPS 與雙人核對。')
        row = conn.execute('''INSERT INTO environment_connections
            (id,project_id,environment_id,connection_ref,engine,
             endpoint_host,endpoint_port,database_name,secret_id,created_by)
            VALUES (%s,%s,%s,%s,'VERTICA','vertica-lab',5433,%s,%s,%s)
            ON CONFLICT (project_id,environment_id,connection_ref) DO NOTHING
            RETURNING *''',
            (uuid4(), project_id, environment_id, data.connection_ref,
             data.database_name, uuid4(), actor.id)).fetchone()
        if not row:
            raise DomainError(409, 'CONNECTION_REF_EXISTS', '此環境已使用該連線名稱。')
        emit(conn, actor.id, project_id, 'connection_registered', row['id'],
             {'environment_id': str(environment_id),
              'connection_ref': data.connection_ref, 'engine': 'VERTICA'})
        return safe_view(row), 201

    value, _ = service.command(
        actor, project_id, key,
        {'operation': 'register_connection', 'environment_id': str(environment_id),
         **data.model_dump(mode='json')}, action, roles={'project_admin'})
    return value


@router.post('/{connection_id}/revoke', response_model=ConnectionView)
def revoke_connection(project_id: UUID, environment_id: UUID, connection_id: UUID,
                      actor: Identity, key: Key = None,
                      if_match: Annotated[str | None, Header(alias='If-Match')] = None):
    def action(conn):
        environment(conn, project_id, environment_id)
        row = conn.execute('''SELECT * FROM environment_connections
            WHERE project_id=%s AND environment_id=%s AND id=%s FOR UPDATE''',
            (project_id, environment_id, connection_id)).fetchone()
        if not row:
            raise DomainError(404, 'CONNECTION_NOT_FOUND', '找不到此環境連線。')
        if if_match is None:
            raise DomainError(428, 'IF_MATCH_REQUIRED', '撤銷必須附帶版本。')
        if if_match != f'"{row["version"]}"':
            raise DomainError(409, 'CONNECTION_VERSION_CONFLICT', '連線版本已變更，請重新載入。')
        if row['credential_state'] == 'REVOKED':
            raise DomainError(409, 'CONNECTION_REVOKED', '連線已撤銷。')
        changed = conn.execute('''UPDATE environment_connections
            SET credential_state='REVOKED', verified_at=NULL,
                version=version+1, updated_at=now()
            WHERE project_id=%s AND environment_id=%s AND id=%s
            RETURNING *''', (project_id, environment_id, connection_id)).fetchone()
        emit(conn, actor.id, project_id, 'connection_revoked', connection_id,
             {'environment_id': str(environment_id),
              'connection_ref': changed['connection_ref']})
        return safe_view(changed), 200

    value, _ = service.command(
        actor, project_id, key,
        {'operation': 'revoke_connection', 'environment_id': str(environment_id),
         'connection_id': str(connection_id), 'if_match': if_match},
        action, roles={'project_admin'})
    return value


@router.post('/{connection_id}/activate', response_model=ConnectionView)
def activate_connection(project_id: UUID, environment_id: UUID, connection_id: UUID,
                        actor: Identity, key: Key = None,
                        if_match: Annotated[str | None, Header(alias='If-Match')] = None):
    def action(conn):
        env = environment(conn, project_id, environment_id)
        if env['mode'] != 'TRIAL':
            raise DomainError(409, 'PRODUCTION_CONNECTION_NOT_READY',
                              '正式連線尚未完成 HTTPS 與雙人核對。')
        row = conn.execute('''SELECT * FROM environment_connections
            WHERE project_id=%s AND environment_id=%s AND id=%s FOR UPDATE''',
            (project_id, environment_id, connection_id)).fetchone()
        if not row:
            raise DomainError(404, 'CONNECTION_NOT_FOUND', '找不到此環境連線。')
        if if_match is None:
            raise DomainError(428, 'IF_MATCH_REQUIRED', '啟用必須附帶版本。')
        if if_match != f'"{row["version"]}"':
            raise DomainError(409, 'CONNECTION_VERSION_CONFLICT', '連線版本已變更，請重新載入。')
        if row['credential_state'] != 'UNPROVISIONED' or row['database_name'] != 'AIServer':
            raise DomainError(409, 'CONNECTION_ACTIVATION_DENIED', '此試用連線不能啟用。')
        proof = conn.execute('''SELECT * FROM connection_proofs
            WHERE project_id=%s AND environment_id=%s AND connection_id=%s
              AND connection_version=%s AND secret_id=%s
              AND endpoint_host=%s AND endpoint_port=%s AND database_name=%s
              AND credential_source='P0_LAB' AND runner_verified AND verifier_verified
              AND probe_image_digest=%s AND verified_at<=now() AND expires_at>now()
              AND consumed_at IS NULL
            ORDER BY verified_at DESC,id LIMIT 1 FOR UPDATE''',
            (project_id, environment_id, connection_id, row['version'], row['secret_id'],
             row['endpoint_host'], row['endpoint_port'], row['database_name'],
             PROBE_IMAGE_DIGEST)).fetchone()
        if not proof:
            raise DomainError(409, 'CONNECTION_PROOF_REQUIRED', '需要有效的雙角色隔離連線驗證。')
        changed = conn.execute('''UPDATE environment_connections
            SET credential_state='ACTIVE', credential_source='P0_LAB',
                verified_at=%s, version=version+1, updated_at=now()
            WHERE project_id=%s AND environment_id=%s AND id=%s
            RETURNING *''', (proof['verified_at'], project_id, environment_id,
                            connection_id)).fetchone()
        conn.execute('UPDATE connection_proofs SET consumed_at=now() WHERE id=%s',
                     (proof['id'],))
        emit(conn, actor.id, project_id, 'connection_activated', connection_id,
             {'environment_id': str(environment_id), 'proof_id': str(proof['id']),
              'connection_ref': changed['connection_ref']})
        return safe_view(changed), 200

    value, _ = service.command(
        actor, project_id, key,
        {'operation': 'activate_connection', 'environment_id': str(environment_id),
         'connection_id': str(connection_id), 'if_match': if_match},
        action, roles={'project_admin'})
    return value
