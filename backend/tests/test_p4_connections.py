import os
from uuid import UUID

import pytest
from app.db import connect
from test_auth import admin, auth_env, create_user

__all__ = ['admin', 'auth_env']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def test_trial_connection_reference_is_scoped_idempotent_and_secret_free(admin):
    platform, _, _ = admin
    owner, _, owner_id = create_user(platform, 'p4-owner',
                                     ['project_admin', 'operator'])
    project = platform.post('/api/projects', json={'name': 'P4 Alpha',
                                                    'owner_id': owner_id}).json()['id']
    base = f'/api/projects/{project}'
    env = owner.post(base + '/environments', json={'name': 'Trial',
                                                  'mode': 'TRIAL'}).json()['id']
    route = base + f'/environments/{env}/connections'
    body = {'connection_ref': 'trial', 'database_name': 'docker'}
    key = {'Idempotency-Key': 'register-trial'}
    assert platform.get(route).status_code == 403
    assert platform.post(route, json=body).status_code == 403
    rejected = owner.post(route, json={**body, 'password': 'must-never-be-saved'})
    assert rejected.status_code == 422
    assert owner.post(route, json={**body, 'endpoint_host': 'example.invalid'}).status_code == 422
    created = owner.post(route, json=body, headers=key)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row['project_id'] == project and row['environment_id'] == env
    assert row['endpoint_host'] == 'vertica-lab' and row['endpoint_port'] == 5433
    assert row['engine'] == 'VERTICA' and row['credential_state'] == 'UNPROVISIONED'
    assert row['verified_at'] is None
    assert all('secret' not in field and 'password' not in field for field in row)
    assert owner.post(route, json=body, headers=key).json() == row
    assert owner.post(route, json={**body, 'database_name': 'changed'},
                      headers=key).json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    assert owner.post(route, json=body).json()['error']['code'] == 'CONNECTION_REF_EXISTS'
    assert owner.get(route).json() == [row]
    with connect() as conn:
        saved = conn.execute('SELECT * FROM environment_connections WHERE id=%s',
                             (UUID(row['id']),)).fetchone()
        assert saved['credential_state'] == 'UNPROVISIONED'
        assert saved['secret_id'] and saved['verified_at'] is None
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='connection_registered'").fetchone()['n'] == 1
        assert conn.execute('SELECT count(*) n FROM outbox').fetchone()['n'] >= 1


def test_connection_environment_grant_and_cross_project_boundary(admin):
    platform, _, _ = admin
    owner, _, owner_id = create_user(platform, 'p4-admin', ['project_admin'])
    operator, _, operator_id = create_user(platform, 'p4-operator', ['operator'])
    project = platform.post('/api/projects', json={'name': 'P4 Scope',
                                                    'owner_id': owner_id}).json()['id']
    base = f'/api/projects/{project}'
    env = owner.post(base + '/environments', json={'name': 'Trial',
                                                  'mode': 'TRIAL'}).json()['id']
    prod = owner.post(base + '/environments', json={'name': 'Formal',
                                                   'mode': 'PRODUCTION'}).json()['id']
    route = base + f'/environments/{env}/connections'
    assert owner.post(route, json={'connection_ref': 'trial',
                                   'database_name': 'docker'}).status_code == 201
    assert owner.post(base + f'/environments/{prod}/connections',
                      json={'connection_ref': 'formal', 'database_name': 'docker'}).json()[
                          'error']['code'] == 'PRODUCTION_CONNECTION_NOT_READY'
    assert owner.put(base + f'/members/{operator_id}',
                     json={'roles': ['operator']}).status_code == 200
    assert operator.get(route).status_code == 403
    assert owner.put(base + f'/environments/{env}/grants/{operator_id}',
                     json={'actions': ['execute']}).status_code == 200
    assert len(operator.get(route).json()) == 1
    assert operator.post(route, json={'connection_ref': 'extra',
                                      'database_name': 'docker'}).status_code == 403
    assert owner.put(base + f'/environments/{env}/grants/{operator_id}',
                     json={'actions': []}).status_code == 200
    assert operator.get(route).status_code == 403
    other = platform.post('/api/projects', json={'name': 'Other P4',
                                                 'owner_id': owner_id}).json()['id']
    assert owner.get(f'/api/projects/{other}/environments/{env}/connections').status_code == 404
    assert owner.get(base + f'/environments/{prod}/connections').json() == []


def test_connection_revoke_is_scoped_versioned_and_audited(admin):
    platform, _, _ = admin
    owner, _, owner_id = create_user(platform, 'p4-revoke-owner',
                                     ['project_admin'])
    other, _, _other_id = create_user(platform, 'p4-revoke-other',
                                     ['project_admin'])
    project = platform.post('/api/projects', json={'name': 'P4 Revoke',
                                                    'owner_id': owner_id}).json()['id']
    env = owner.post(f'/api/projects/{project}/environments',
                     json={'name': 'Trial', 'mode': 'TRIAL'}).json()['id']
    base = f'/api/projects/{project}/environments/{env}/connections'
    created = owner.post(base, json={'connection_ref': 'trial',
                                      'database_name': 'docker'}).json()
    route = base + f'/{created["id"]}/revoke'
    headers = {'Idempotency-Key': 'revoke-trial', 'If-Match': '"1"'}
    assert other.post(route, json={}, headers=headers).status_code == 403
    assert platform.post(route, json={}, headers=headers).status_code == 403
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'missing-version'}).status_code == 428
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'stale',
                                      'If-Match': '"0"'}).status_code == 409
    revoked = owner.post(route, json={}, headers=headers)
    assert revoked.status_code == 200, revoked.text
    row = revoked.json()
    assert row['credential_state'] == 'REVOKED' and row['verified_at'] is None
    assert row['version'] == 2
    assert owner.post(route, json={}, headers=headers).json() == row
    assert owner.post(route, json={}, headers={'Idempotency-Key': 'different',
                                      'If-Match': '"2"'}).json()['error']['code'] == 'CONNECTION_REVOKED'
    assert owner.get(base).json() == [row]
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='connection_revoked' AND subject_id=%s", (UUID(created['id']),)).fetchone()['n'] == 1
