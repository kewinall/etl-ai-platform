import hashlib
import os
from uuid import UUID

import psycopg
import pytest
from app.db import connect
from test_active_sources import BATCH, choose, ready_upload
from test_auth import admin, auth_env
from test_design_reviews import confirm_intent, request
from test_design_versions import payload, save
from test_reviews import approve, review_project, submit
from test_uploads import source

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def _ready(review_project, tmp_path, *, target_schema='synthetic',
           connection_ref='trial'):
    admin, client, user_id, base, job, review = review_project
    source_row = source(client, base, job)
    upload = ready_upload(client, base, source_row, tmp_path)
    assert choose(client, base, source_row, upload).status_code == 201
    design_input = payload(client, base, job, review['revision_id'], source_row,
                           target_schema=target_schema,
                           connection_ref=connection_ref)
    design_response = save(client, base, job, design_input)
    assert design_response.status_code == 201, design_response.text
    design = design_response.json()
    assert approve(client, base, submit(client, base, job, review)).status_code == 200
    assert confirm_intent(client, base, job, design).status_code == 201
    route = base + f'/jobs/{job}/candidates'
    body = {'design_revision_id': design['id'],
            'environment_id': review['environment_id'], **BATCH}
    return admin, client, user_id, base, job, review, design, route, body, source_row


def test_candidate_requires_s3_then_is_immutable_downloadable_and_idempotent(review_project, tmp_path):
    admin, client, user_id, base, job, review, design, route, body, _ = _ready(
        review_project, tmp_path)
    first_attempt = client.post(route, json=body)
    assert first_attempt.json()['error']['code'] == 'CANDIDATE_S3_APPROVAL_REQUIRED', first_attempt.text
    s3 = submit(client, base, job, request(review, design))
    assert approve(client, base, s3).status_code == 200
    key = {'Idempotency-Key': 'candidate-once'}
    created = client.post(route, json=body, headers=key)
    assert created.status_code == 201, created.text
    candidate = created.json()
    assert candidate['execution_ready'] is False
    assert client.post(route, json=body, headers=key).json() == candidate
    changed = {**body, 'batch_code': 'OTHER'}
    assert client.post(route, json=changed, headers=key).json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    detail = client.get(route + '/' + candidate['id'])
    assert detail.status_code == 200, detail.text
    assert detail.json()['basis_current'] is True
    assert detail.json()['execution_ready'] is False
    download = client.get(route + '/' + candidate['id'] + '/download')
    assert download.status_code == 200
    assert hashlib.sha256(download.content).hexdigest() == candidate['hpl_sha256']
    assert download.headers['X-Execution-Ready'] == 'false'
    assert download.headers['X-Candidate-Basis-Current'] == 'true'
    assert len(client.get(route).json()) == 1
    assert admin.get(route + '/' + candidate['id']).status_code == 403
    assert admin.get(route + '/' + candidate['id'] + '/download').status_code == 403
    with connect() as conn:
        row = conn.execute('SELECT hpl_bytes,manifest FROM generated_candidates WHERE id=%s',
                           (candidate['id'],)).fetchone()
        assert row['hpl_bytes'] == download.content
        assert row['manifest']['execution_ready'] is False
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='candidate_created'").fetchone()['n'] == 1
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('UPDATE generated_candidates SET hpl_bytes=%s WHERE id=%s',
                     (b'changed', candidate['id']))
    other = admin.post('/api/projects', json={'name': 'other-candidate',
                                               'owner_id': user_id}).json()['id']
    assert client.get(f'/api/projects/{other}/jobs/{job}/candidates/{candidate["id"]}').status_code == 403
    another = client.post(base + '/jobs', json={'name': 'other-job'}).json()['id']
    assert client.get(base + f'/jobs/{another}/candidates/{candidate["id"]}').status_code == 404


def test_candidate_loses_current_basis_after_design_change(review_project, tmp_path):
    _, client, _, base, job, review, design, route, body, source_row = _ready(
        review_project, tmp_path)
    assert approve(client, base, submit(client, base, job,
                                        request(review, design))).status_code == 200
    response = client.post(route, json=body)
    assert response.status_code == 201, response.text
    candidate = response.json()
    assert client.get(route + '/' + candidate['id']).json()['basis_current'] is True
    updated = save(client, base, job,
                   payload(client, base, job, review['revision_id'], source_row), 1)
    assert updated.status_code == 201, updated.text
    state = client.get(route + '/' + candidate['id']).json()
    assert state['basis_current'] is False
    assert state['execution_ready'] is False
    assert state['blocking_reason'] == 'CANDIDATE_DESIGN_STALE'
    historical = client.get(route + '/' + candidate['id'] + '/download')
    assert historical.status_code == 200
    assert historical.headers['X-Candidate-Basis-Current'] == 'false'
    assert client.post(route, json=body).json()['error']['code'] == 'CANDIDATE_DESIGN_STALE'


def test_candidate_approval_revocation_and_wrong_environment_denied(review_project, tmp_path):
    _, client, user_id, base, job, review, design, route, body, _ = _ready(
        review_project, tmp_path)
    assert approve(client, base, submit(client, base, job,
                                        request(review, design))).status_code == 200
    response = client.post(route, json=body)
    assert response.status_code == 201, response.text
    candidate = response.json()
    with connect() as conn:
        approval_id = UUID(candidate['approval_id'])
        conn.execute('''INSERT INTO approval_invalidations
            (approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
            VALUES (%s,%s,%s,'TEST_INVALIDATION',3)''',
            (approval_id, UUID(base.split('/')[-1]), UUID(review['revision_id'])))
    state = client.get(route + '/' + candidate['id']).json()
    assert state['basis_current'] is False
    assert state['blocking_reason'] == 'CANDIDATE_S3_APPROVAL_REQUIRED'
    assert client.post(route, json=body).json()['error']['code'] == 'CANDIDATE_S3_APPROVAL_REQUIRED'
    assert client.put(base + f'/members/{user_id}', json={'roles': []}).status_code == 200
    assert client.get(route + '/' + candidate['id'] + '/download').status_code == 403


def test_candidate_selection_change_invalidates_old_bytes(review_project, tmp_path):
    _, client, _, base, job, review, design, route, body, source_row = _ready(
        review_project, tmp_path)
    assert approve(client, base, submit(client, base, job,
                                        request(review, design))).status_code == 200
    candidate = client.post(route, json=body).json()
    assert client.get(route + '/' + candidate['id']).json()['basis_current'] is True
    replacement = ready_upload(client, base, source_row, tmp_path,
                               b'id,amount\n002,20.00\n')
    assert choose(client, base, source_row, replacement, 1).status_code == 200
    state = client.get(route + '/' + candidate['id']).json()
    assert state['basis_current'] is False
    assert state['blocking_reason'] == 'CANDIDATE_BASIS_CHANGED'
    next_candidate = client.post(route, json=body)
    assert next_candidate.status_code == 201, next_candidate.text
    assert next_candidate.json()['dataset_digest'] != candidate['dataset_digest']
    assert client.get(route + '/' + next_candidate.json()['id']).json()['basis_current'] is True
