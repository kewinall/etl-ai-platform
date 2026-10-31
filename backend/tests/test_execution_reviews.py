import os
from uuid import uuid4

import pytest
from app.db import connect
from test_active_sources import BATCH
from test_auth import admin, auth_env
from test_design_reviews import request
from test_evaluation_receipts import run
from test_p3_candidates import _ready
from test_p4_activation import insert_proof
from test_reviews import approve, review_project, submit
from test_testsets import confirm, plan, save

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def prepared(review_project, tmp_path, *, target_schema='synthetic',
             connection_ref='trial'):
    _, client, user_id, base, job, review, design, route, body, source_row = _ready(
        review_project, tmp_path, target_schema=target_schema,
        connection_ref=connection_ref)
    s3 = submit(client, base, job, request(review, design))
    assert approve(client, base, s3).status_code == 200
    candidate_response = client.post(route, json=body)
    assert candidate_response.status_code == 201, candidate_response.text
    candidate = candidate_response.json()
    testset_route = base + f'/jobs/{job}/testset'
    source_id = source_row['source_id']
    saved = save(client, testset_route, {'design_revision_id': design['id'],
                                        'plan': plan(source_id)})
    assert saved.status_code == 201, saved.text
    testset = saved.json()
    oracle = confirm(client, testset_route, testset, review['environment_id'])
    assert oracle.status_code == 201, oracle.text
    context = client.get(testset_route + f'/revisions/{testset["id"]}/confirmation-context',
                         params={'environment_id': review['environment_id']}).json()
    evaluated = run(client, base, job, {
        'testset_revision_id': testset['id'],
        'environment_id': review['environment_id'],
        'fingerprint': context['fingerprint']})
    assert evaluated.status_code == 201, evaluated.text
    receipt = evaluated.json()
    assert receipt['status'] == 'PASS', receipt
    connection_route = base + f'/environments/{review["environment_id"]}/connections'
    created = client.post(connection_route, json={'connection_ref': connection_ref,
                                                  'database_name': 'AIServer'})
    assert created.status_code == 201, created.text
    connection = created.json()
    insert_proof(connection)
    activated = client.post(connection_route + f'/{connection["id"]}/activate',
                            json={}, headers={'If-Match': '"1"'})
    assert activated.status_code == 200, activated.text
    connection = activated.json()
    body = {**review, 'stage': 4, 'evidence': [],
            'candidate_id': candidate['id'],
            'evaluation_receipt_id': receipt['id'],
            'connection_id': connection['id']}
    return client, user_id, base, job, review, candidate, testset, receipt, connection, body


def test_s4_uses_server_evidence_and_rechecks_before_approval(review_project, tmp_path):
    client, _, base, job, _, candidate, _, receipt, connection, body = prepared(
        review_project, tmp_path)
    url = base + f'/jobs/{job}/execution-review-context'
    context = client.get(url, params={key: body[key] for key in
        ('environment_id', 'candidate_id', 'evaluation_receipt_id', 'connection_id')})
    assert context.status_code == 200 and context.json()['ready'], context.text
    assert context.json()['snapshot']['execution_ready'] is False
    assert context.json()['snapshot']['candidate_hpl_sha256'] == candidate['hpl_sha256']
    assert client.post(base + f'/jobs/{job}/reviews', json={**body,
        'evidence': [{'artifact_id': str(uuid4()), 'kind': 'test_plan'}]}).json()['error']['code'] == 'EXECUTION_EVIDENCE_SERVER_ONLY'
    assert client.post(base + f'/jobs/{job}/reviews', json={**body,
        'evaluation_receipt_id': str(uuid4())}).status_code == 404
    item = submit(client, base, job, body)
    assert item['snapshot']['evaluation_digest'] == receipt['digest']
    assert item['snapshot']['connection_version'] == connection['version']
    assert approve(client, base, item).status_code == 200
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='review_approved'").fetchone()['n'] == 3
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='P4_EXECUTION'").fetchone()['n'] == 0


def test_s4_rejects_revoked_connection(review_project, tmp_path):
    client, _, base, job, _, _, _, _, connection, body = prepared(
        review_project, tmp_path)
    item = submit(client, base, job, body)
    route = base + f'/environments/{body["environment_id"]}/connections/{connection["id"]}/revoke'
    revoked = client.post(route, json={}, headers={'If-Match': '"2"'})
    assert revoked.status_code == 200, revoked.text
    result = approve(client, base, item)
    assert result.status_code == 409 and result.json()['error']['code'] == 'CONNECTION_NOT_ACTIVE'
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM approvals a JOIN review_items r ON r.id=a.review_id WHERE r.stage=4").fetchone()['n'] == 0


def test_s4_new_candidate_supersedes_old_approval(review_project, tmp_path):
    client, _, base, job, _, candidate, _, _, _, body = prepared(
        review_project, tmp_path)
    first = submit(client, base, job, body)
    assert approve(client, base, first).status_code == 200
    second_candidate = client.post(base + f'/jobs/{job}/candidates', json={
        'design_revision_id': candidate['design_revision_id'],
        'environment_id': body['environment_id'], **BATCH})
    assert second_candidate.status_code == 201, second_candidate.text
    replacement = submit(client, base, job, {**body,
        'candidate_id': second_candidate.json()['id']})
    assert replacement['id'] != first['id']
    assert approve(client, base, first).status_code == 409
    assert approve(client, base, replacement).status_code == 200
    with connect() as conn:
        invalidation = conn.execute('''SELECT i.reason,i.semantic_restart_stage
            FROM approval_invalidations i JOIN approvals a ON a.id=i.approval_id
            WHERE a.review_id=%s''', (first['id'],)).fetchone()
        assert invalidation == {'reason': 'EXECUTION_REVIEW_CONTEXT_CHANGED',
                                'semantic_restart_stage': 4}
