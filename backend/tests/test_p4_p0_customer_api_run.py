"""Approved P0 customer source through the real API and immutable Run staging."""
import os
from uuid import uuid4

import pytest
import test_execution_reviews
import test_p3_candidates
from app import p4_staging_attempt, p4_write_intent, queue
from app.db import connect
from app.parse_worker import run_once
from test_auth import admin, auth_env
from test_design_reviews import confirm_intent as original_confirm_intent
from test_execution_runs import setup_run
from test_p4_p0_customer_bind import SOURCE_SHA, customer_spec
from test_reviews import review_project
from test_uploads import put, start

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def customer_plan(source_id):
    rows = [
        {'row_id': 'C1', 'region': '北區', 'customer_id': 'C001', 'status': 'ACTIVE'},
        {'row_id': 'C2', 'region': '北區', 'customer_id': None, 'status': 'ACTIVE'},
        {'row_id': 'C3', 'region': '南區', 'customer_id': 'C003', 'status': 'ACTIVE'},
        {'row_id': 'C4', 'region': '南區', 'customer_id': 'C004', 'status': 'ACTIVE'},
        {'row_id': 'C5', 'region': '北區', 'customer_id': 'C005', 'status': 'INACTIVE'},
    ]
    return {'cases': [
        {'id': 'positive', 'purpose': '五筆來源經過濾與分組，人工預期兩筆',
         'requirement_ids': ['R1'], 'samples': {source_id: rows},
         'expected': {'kind': 'ROWS', 'rows': [
             {'region': '北區', 'n_customers': '1'},
             {'region': '南區', 'n_customers': '2'}]}},
        {'id': 'negative', 'purpose': '過長來源列代號必須拒絕',
         'requirement_ids': ['R1'],
         'samples': {source_id: [{**rows[0], 'row_id': 'C123'}]},
         'expected': {'kind': 'ERROR', 'code': 'STRING_LENGTH_EXCEEDED'}},
    ]}


def prepare_customer_run(review_project, tmp_path, admin, monkeypatch, fmt,
                         *, stage_prepare=True):
    """Create one approved API Run with the fixed P0 source and sealed stage."""
    design, contract, raw = customer_spec(fmt)
    contract['fields'][0]['length'] = 3
    source_row = {}

    def create_source(client, base, job):
        response = client.post(base + f'/jobs/{job}/sources', json=contract)
        assert response.status_code == 201, response.text
        source_row.update(response.json())
        return source_row

    def upload_source(client, base, source, scratch):
        upload = start(client, base, source, raw,
                       filename=f'customer.{fmt.lower()}')
        route = base + '/uploads/' + upload['id']
        assert put(client, route + '/chunks/0', content=raw).status_code == 200
        assert client.post(route + '/finalize', json={}).status_code == 200
        assert run_once(uuid4(), scratch / 'parse')
        assert client.get(route).json()['status'] == 'VALID'
        context = client.get(route + '/source-confirmation').json()
        assert context['can_confirm']
        confirmation = client.post(route + '/source-confirmation', json={
            'fingerprint': context['fingerprint'], 'acknowledged': True})
        assert confirmation.status_code == 201, confirmation.text
        return upload

    def design_payload(_client, _base, _job, requirement_id, source,
                       *, target_schema, connection_ref):
        assert target_schema == 'etl_ai_p4_customer'
        assert connection_ref == 'aiserver_trial'
        design['sources'][0].update(source_id=source['source_id'],
                                    contract_revision_id=source['id'])
        return {'requirement_revision_id': requirement_id, 'design': design}

    def confirm(client, base, job, revision):
        return original_confirm_intent(client, base, job, revision, [
            {'rule_id': 'counts', 'output': 'n_customers',
             'meaning': 'COUNT_ROWS'}])

    monkeypatch.setattr(test_p3_candidates, 'source', create_source)
    monkeypatch.setattr(test_p3_candidates, 'ready_upload', upload_source)
    monkeypatch.setattr(test_p3_candidates, 'payload', design_payload)
    monkeypatch.setattr(test_p3_candidates, 'confirm_intent', confirm)
    monkeypatch.setattr(test_execution_reviews, 'plan', customer_plan)
    for flag in ('ETL_AI_P4_RUN_ISSUANCE', 'ETL_AI_P4_QUEUE_BINDING',
                 'ETL_AI_P4_RUNTIME_STAGE', 'ETL_AI_P4_WRITE_INTENT',
                 'ETL_AI_P4_STAGING_PREPARE'):
        monkeypatch.setenv(flag, 'enabled')
    _, owner, operator, _, base, job, connection, _, route, approval = setup_run(
        review_project, tmp_path, admin, target_schema='etl_ai_p4_customer',
        connection_ref='aiserver_trial')
    issued = operator.post(route, json=approval, headers={'If-Match': '"2"'})
    assert issued.status_code == 201, issued.text
    run = issued.json()
    queued = operator.post(base + '/queue', json={
        'job_id': job, 'revision_id': run['revision_id'],
        'environment_id': run['environment_id'], 'kind': 'HOP',
        'purpose': 'EXECUTE', 'run_id': run['id']})
    assert queued.status_code == 201, queued.text
    if not stage_prepare:
        return {'owner': owner, 'operator': operator, 'base': base,
                'run': run, 'queued': queued.json(), 'connection': connection}
    claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
    assert claimed and str(claimed['id']) == queued.json()['id']
    intent = p4_write_intent.begin_write(claimed['id'], claimed['worker_id'],
                                         claimed['epoch'], claimed['lease_token'])
    assert intent['grant_consumed']
    bundle = p4_staging_attempt.prepare_once(
        claimed['id'], claimed['worker_id'], claimed['epoch'],
        claimed['lease_token'])
    manifest = bundle['manifest']
    assert manifest['run_id'] == run['id']
    assert manifest['source_bindings'][0]['source_sha256'] == SOURCE_SHA[fmt]
    assert manifest['source_bindings'][0]['source_row_count'] == 5
    assert manifest['staging_schema'] == 'etl_ai_p4_stage'
    assert manifest['staging_only'] is True
    assert manifest['final_write_authorized'] is False
    with connect() as db:
        scope = db.execute('''SELECT snapshot FROM execution_publication_plans
            WHERE run_id=%s''', (run['id'],)).fetchone()['snapshot']
        assert scope['scope']['schema'] == 'etl_ai_p4_customer'
        assert scope['scope']['table'] == 'region_counts'
        assert scope['target_spec']['connection_ref'] == 'aiserver_trial'
        assert str(db.execute('''SELECT connection_id FROM queue_tasks
            WHERE id=%s''', (claimed['id'],)).fetchone()['connection_id']) == connection['id']
    return {'owner': owner, 'operator': operator, 'base': base,
            'run': run, 'task': claimed, 'intent': intent,
            'bundle': bundle, 'connection': connection}


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_approved_customer_run_seals_five_row_source(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_customer_run(review_project, tmp_path, admin,
                                    monkeypatch, fmt)
    prepared['owner'].close()
    prepared['operator'].close()


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_customer_run_can_wait_for_physical_worker_without_consuming_grant(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_customer_run(review_project, tmp_path, admin,
                                    monkeypatch, fmt, stage_prepare=False)
    assert prepared['queued']['status'] == 'QUEUED'
    with connect() as db:
        grant = db.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                           (prepared['run']['id'],)).fetchone()
        stage = db.execute('''SELECT count(*) n FROM execution_staging_attempts
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n']
    assert grant['state'] == 'ISSUED'
    assert stage == 0
    prepared['owner'].close()
    prepared['operator'].close()
