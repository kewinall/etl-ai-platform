import os
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from app.db import connect
from app.p4_connection_api import PROBE_IMAGE_DIGEST
from psycopg import Error
from test_auth import admin, auth_env, create_user
from test_queue import add, queue_project

scripts = next(parent / 'scripts' for parent in Path(__file__).resolve().parents
               if (parent / 'scripts' / 'p4_execution_gate.py').is_file())
sys.path.insert(0, str(scripts))
import p4_execution_gate as gate

__all__ = ['admin', 'auth_env', 'queue_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def setup_connection(platform, label='P4 Proof'):
    owner, _, owner_id = create_user(platform, 'p4-proof-owner', ['project_admin'])
    project = platform.post('/api/projects', json={'name': label,
                                                  'owner_id': owner_id}).json()['id']
    env = owner.post(f'/api/projects/{project}/environments',
                     json={'name': 'Trial', 'mode': 'TRIAL'}).json()['id']
    route = f'/api/projects/{project}/environments/{env}/connections'
    item = owner.post(route, json={'connection_ref': 'trial',
                                   'database_name': 'AIServer'}).json()
    return owner, project, env, item, route + '/' + item['id'] + '/activate'


def insert_proof(item, *, secret_id=None, version=None, expired=False,
                 runner=True, verifier=True):
    proof_id = uuid4()
    with connect() as conn:
        row = conn.execute('SELECT secret_id FROM environment_connections WHERE id=%s',
                           (UUID(item['id']),)).fetchone()
        conn.execute('''INSERT INTO connection_proofs
            (id,project_id,environment_id,connection_id,connection_version,
             secret_id,endpoint_host,endpoint_port,database_name,credential_source,
             runner_verified,verifier_verified,probe_image_digest,verified_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,'vertica-lab',5433,'AIServer','P0_LAB',
                    %s,%s,%s,
                    now() - interval '1 minute' - %s * interval '20 minutes',
                    now() + interval '14 minutes' - %s * interval '20 minutes')''',
            (proof_id, UUID(item['project_id']), UUID(item['environment_id']),
             UUID(item['id']), version or item['version'], secret_id or row['secret_id'],
             runner, verifier, PROBE_IMAGE_DIGEST, int(expired), int(expired)))
    return proof_id


def test_activate_requires_scoped_fresh_two_role_proof_and_is_idempotent(admin):
    platform, _, _ = admin
    owner, _, _, item, route = setup_connection(platform)
    outsider, _, _ = create_user(platform, 'p4-proof-outsider', ['project_admin'])
    headers = {'Idempotency-Key': 'activate-1', 'If-Match': '"1"'}
    assert outsider.post(route, json={}, headers=headers).status_code == 403
    assert platform.post(route, json={}, headers=headers).status_code == 403
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'no-etag'}).status_code == 428
    assert owner.post(route, json={}, headers=headers).json()['error']['code'] == 'CONNECTION_PROOF_REQUIRED'
    insert_proof(item, secret_id=uuid4())
    insert_proof(item, version=99)
    insert_proof(item, expired=True)
    insert_proof(item, runner=False)
    assert owner.post(route, json={}, headers=headers).json()['error']['code'] == 'CONNECTION_PROOF_REQUIRED'
    proof_id = insert_proof(item)
    active = owner.post(route, json={}, headers=headers)
    assert active.status_code == 200, active.text
    row = active.json()
    assert row['credential_state'] == 'ACTIVE' and row['version'] == 2
    assert row['verified_at'] is not None
    assert all('secret' not in key and 'password' not in key for key in row)
    assert owner.post(route, json={}, headers=headers).json() == row
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'activate-1',
                                               'If-Match': '"2"'}).json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'activate-2',
                                               'If-Match': '"1"'}).json()['error']['code'] == 'CONNECTION_VERSION_CONFLICT'
    with connect() as conn:
        proof = conn.execute('SELECT * FROM connection_proofs WHERE id=%s',
                             (proof_id,)).fetchone()
        assert proof['consumed_at'] is not None
        saved = conn.execute('SELECT credential_source FROM environment_connections WHERE id=%s',
                             (UUID(item['id']),)).fetchone()
        assert saved['credential_source'] == 'P0_LAB'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='connection_activated' AND subject_id=%s",
                            (UUID(item['id']),)).fetchone()['n'] == 1
        assert conn.execute('''SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id
            WHERE a.kind='connection_activated' AND a.subject_id=%s''',
            (UUID(item['id']),)).fetchone()['n'] == 1


def test_proof_cannot_be_changed_or_reused_after_revoke(admin):
    platform, _, _ = admin
    owner, _, _, item, route = setup_connection(platform, 'P4 Proof Revoke')
    proof_id = insert_proof(item)
    with connect() as conn:
        with pytest.raises(Error):
            conn.execute('UPDATE connection_proofs SET runner_verified=false WHERE id=%s',
                         (proof_id,))
            conn.commit()
        conn.rollback()
    headers = {'Idempotency-Key': 'activate', 'If-Match': '"1"'}
    assert owner.post(route, json={}, headers=headers).status_code == 200
    base = route.removesuffix('/activate')
    assert owner.post(base + '/revoke', json={}, headers={
        'Idempotency-Key': 'revoke', 'If-Match': '"2"'}).status_code == 200
    assert owner.post(route, json={}, headers={
        'Idempotency-Key': 'reactivate', 'If-Match': '"3"'}).json()['error']['code'] == 'CONNECTION_ACTIVATION_DENIED'


def test_active_connection_gate_rechecks_grant_and_revoke_against_database(admin, monkeypatch):
    platform, _, _ = admin
    owner, _, owner_id = create_user(platform, 'p4-gate-owner',
                                     ['project_admin', 'operator'])
    project = platform.post('/api/projects', json={'name': 'P4 Gate Recheck',
                                                   'owner_id': owner_id}).json()['id']
    base = f'/api/projects/{project}'
    assert owner.put(base + f'/members/{owner_id}',
                     json={'roles': ['project_admin', 'operator']}).status_code == 200
    env = owner.post(base + '/environments',
                     json={'name': 'Trial', 'mode': 'TRIAL'}).json()['id']
    grant = base + f'/environments/{env}/grants/{owner_id}'
    assert owner.put(grant, json={'actions': ['execute']}).status_code == 200
    route = base + f'/environments/{env}/connections'
    item = owner.post(route, json={'connection_ref': 'trial',
                                   'database_name': 'AIServer'}).json()
    insert_proof(item)
    active = owner.post(route + f'/{item["id"]}/activate', json={}, headers={
        'Idempotency-Key': 'gate-activate', 'If-Match': '"1"'})
    assert active.status_code == 200, active.text

    def catalog(project_id, environment_id, connection_id):
        with connect() as conn:
            row = conn.execute('''SELECT c.*,e.mode FROM environment_connections c
                JOIN environments e ON e.project_id=c.project_id AND e.id=c.environment_id
                WHERE c.project_id=%s AND c.environment_id=%s AND c.id=%s''',
                (UUID(project_id), UUID(environment_id), UUID(connection_id))).fetchone()
        assert row is not None
        return {key: str(value) if isinstance(value, UUID) else value
                for key, value in row.items()}

    def test_database(args, **_kwargs):
        if args[:2] == ['docker', 'compose']:
            return SimpleNamespace(stdout='isolated-test-db')
        assert args[:3] == ['docker', 'exec', 'isolated-test-db']
        statement = args[args.index('-c') + 1]
        with connect() as conn:
            row = conn.execute(statement).fetchone()
        return SimpleNamespace(stdout='t' if next(iter(row.values())) else 'f')

    monkeypatch.setattr(gate.credentials, 'lookup', catalog)
    monkeypatch.setattr(gate.subprocess, 'run', test_database)
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: None)
    scope = (project, env, item['id'], owner_id)
    assert gate.check(*scope)['write_authorized'] is False

    assert owner.put(grant, json={'actions': []}).status_code == 200
    with pytest.raises(RuntimeError, match='execute grant denied'):
        gate.check(*scope)
    assert owner.put(grant, json={'actions': ['execute']}).status_code == 200
    assert gate.check(*scope)['result'] == 'P4_CONNECTION_GATE_PASS'

    revoked = owner.post(route + f'/{item["id"]}/revoke', json={}, headers={
        'Idempotency-Key': 'gate-revoke', 'If-Match': '"2"'})
    assert revoked.status_code == 200, revoked.text
    with pytest.raises(RuntimeError, match='not verified and active'):
        gate.check(*scope)


def test_p4_task_scope_and_purpose_are_constrained_without_public_dispatch(queue_project):
    _, operator, _, base, payload = queue_project
    route = base + f'/environments/{payload["environment_id"]}/connections'
    connection = operator.post(route, json={'connection_ref': 'trial',
                                            'database_name': 'AIServer'}).json()
    task_id = add(operator, base, {**payload, 'kind': 'HOP'})
    assert operator.post(base + '/queue', json={**payload, 'kind': 'HOP',
                                               'purpose': 'P4_EXECUTION'}).status_code == 422
    with connect() as conn:
        with pytest.raises(Error):
            conn.execute('UPDATE queue_tasks SET connection_id=%s WHERE id=%s',
                         (UUID(connection['id']), UUID(task_id)))
        conn.rollback()
        with pytest.raises(Error):
            conn.execute("UPDATE queue_tasks SET purpose='P4_EXECUTION' WHERE id=%s",
                         (UUID(task_id),))
        conn.rollback()
        with pytest.raises(Error):
            conn.execute('''UPDATE queue_tasks SET purpose='P4_EXECUTION',connection_id=%s
                WHERE id=%s''', (uuid4(), UUID(task_id)))
        conn.rollback()
        # P4 now also requires an immutable Run binding; a connection alone
        # cannot turn a controlled test into an execution task.
        with pytest.raises(Error):
            conn.execute('''UPDATE queue_tasks SET purpose='P4_EXECUTION',connection_id=%s
                WHERE id=%s''', (UUID(connection['id']), UUID(task_id)))
        conn.rollback()
        row = conn.execute('SELECT purpose,connection_id,run_id FROM queue_tasks WHERE id=%s',
                           (UUID(task_id),)).fetchone()
        assert row == {'purpose': 'CONTROLLED_TEST', 'connection_id': None, 'run_id': None}
