"""Approve the complete P0 decimal source through the real S2–S4 API Run."""
import os
from uuid import uuid4

import pytest
import test_execution_reviews
import test_p3_candidates
from app import p4_staging_attempt, p4_staging_verification, p4_write_intent, queue
from app.contracts import DomainError
from app.db import connect
from app.parse_worker import run_once
from test_auth import admin, auth_env
from test_design_reviews import confirm_intent as original_confirm_intent
from test_execution_runs import setup_run
from test_p4_p0_decimal_bind import SOURCE_SHA, ZERO_SOURCE_SHA, decimal_spec
from test_reviews import review_project
from test_uploads import put, start

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def decimal_plan(source_id, variant='five'):
    rows = [
        {'row_id': 'A1', 'group_id': 'G1', 'amount': '10.25', 'quantity': '2'},
        {'row_id': 'A2', 'group_id': 'G1', 'amount': None, 'quantity': '1'},
        {'row_id': 'A3', 'group_id': 'G2', 'amount': '0.00', 'quantity': '0'},
        {'row_id': 'A4', 'group_id': 'G2', 'amount': '-3.50', 'quantity': '3'},
        {'row_id': 'A5', 'group_id': None, 'amount': '100.00', 'quantity': '1'},
    ]
    if variant == 'zero':
        rows = []
    return {'cases': [
        {'id': 'positive', 'purpose': ('P0 零列來源不產生輸出' if variant == 'zero'
                                     else 'P0 五筆原列小數與 NULL 精確保留'),
         'requirement_ids': ['R1'], 'samples': {source_id: rows},
         'expected': {'kind': 'ROWS', 'rows': rows}},
        {'id': 'negative', 'purpose': '來源列代號超長必須拒絕',
         'requirement_ids': ['R1'],
         'samples': {source_id: [{
             'row_id': 'A123', 'group_id': 'G1', 'amount': '10.25',
             'quantity': '2'}]},
         'expected': {'kind': 'ERROR', 'code': 'STRING_LENGTH_EXCEEDED'}},
    ]}


def prepare_decimal_run(review_project, tmp_path, admin, monkeypatch, fmt,
                        *, stage_prepare=True, variant='five'):
    design, contract, raw = decimal_spec(fmt, variant)
    contract['fields'][0]['length'] = 2
    source_row = {}

    def create_source(client, base, job):
        response = client.post(base + f'/jobs/{job}/sources', json=contract)
        assert response.status_code == 201, response.text
        source_row.update(response.json())
        return source_row

    def upload_source(client, base, source, scratch):
        upload = start(client, base, source, raw,
                       filename=('p0_decimal_empty.csv' if variant == 'zero'
                                 else f'p0_decimal.{fmt.lower()}'))
        route = base + '/uploads/' + upload['id']
        assert put(client, route + '/chunks/0', content=raw).status_code == 200
        assert client.post(route + '/finalize', json={}).status_code == 200
        assert run_once(uuid4(), scratch / 'parse')
        assert client.get(route).json()['status'] == 'VALID'
        context = client.get(route + '/source-confirmation').json()
        assert context['can_confirm']
        response = client.post(route + '/source-confirmation', json={
            'fingerprint': context['fingerprint'], 'acknowledged': True})
        assert response.status_code == 201, response.text
        return upload

    def design_payload(_client, _base, _job, requirement_id, source,
                       *, target_schema, connection_ref):
        assert target_schema == 'etl_ai_p4_decimal'
        assert connection_ref == 'aiserver_trial'
        design['sources'][0].update(source_id=source['source_id'],
                                    contract_revision_id=source['id'])
        return {'requirement_revision_id': requirement_id, 'design': design}

    def confirm(client, base, job, revision):
        return original_confirm_intent(client, base, job, revision)

    monkeypatch.setattr(test_p3_candidates, 'source', create_source)
    monkeypatch.setattr(test_p3_candidates, 'ready_upload', upload_source)
    monkeypatch.setattr(test_p3_candidates, 'payload', design_payload)
    monkeypatch.setattr(test_p3_candidates, 'confirm_intent', confirm)
    monkeypatch.setattr(test_execution_reviews, 'plan',
                        lambda source_id: decimal_plan(source_id, variant))
    for flag in ('ETL_AI_P4_RUN_ISSUANCE', 'ETL_AI_P4_QUEUE_BINDING',
                 'ETL_AI_P4_RUNTIME_STAGE', 'ETL_AI_P4_WRITE_INTENT',
                 'ETL_AI_P4_STAGING_PREPARE'):
        monkeypatch.setenv(flag, 'enabled')
    _, owner, operator, _, base, job, connection, _, route, approval = setup_run(
        review_project, tmp_path, admin, target_schema='etl_ai_p4_decimal',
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
    assert manifest['source_bindings'][0]['source_sha256'] == (
        ZERO_SOURCE_SHA if variant == 'zero' else SOURCE_SHA[fmt])
    assert manifest['source_bindings'][0]['source_row_count'] == (0 if variant == 'zero' else 5)
    assert manifest['staging_schema'] == 'etl_ai_p4_stage'
    assert manifest['staging_only'] is True
    assert manifest['final_write_authorized'] is False
    assert manifest['staging_columns'] == [
        {'position': position, 'stream_name': name,
         'staging_column': f'c{position:04d}'}
        for position, name in enumerate(
            ('row_id', 'group_id', 'amount', 'quantity'), 1)]
    with connect() as db:
        scope = db.execute('''SELECT snapshot FROM execution_publication_plans
            WHERE run_id=%s''', (run['id'],)).fetchone()['snapshot']
        assert scope['scope']['schema'] == 'etl_ai_p4_decimal'
        assert scope['scope']['table'] == 'raw_rows'
        assert scope['target_spec']['connection_ref'] == 'aiserver_trial'
        assert str(db.execute('''SELECT connection_id FROM queue_tasks
            WHERE id=%s''', (claimed['id'],)).fetchone()['connection_id']) == connection['id']
    return {'owner': owner, 'operator': operator, 'base': base,
            'run': run, 'task': claimed, 'intent': intent,
            'bundle': bundle, 'connection': connection}


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_approved_decimal_run_seals_four_column_five_row_source(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
                                   monkeypatch, fmt)
    prepared['owner'].close()
    prepared['operator'].close()


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_decimal_run_can_wait_without_consuming_grant(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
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


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_decimal_stage_receipt_requires_exact_pinned_verifier(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
                                   monkeypatch, fmt)
    task, bundle = prepared['task'], prepared['bundle']
    manifest = bundle['manifest']
    facts = {
        'profile': p4_staging_verification.DECIMAL_PROFILE,
        'run_id': prepared['run']['id'], 'task_id': str(task['id']),
        'epoch': task['epoch'], 'intent_id': prepared['intent']['intent_id'],
        'staging_manifest_digest': manifest['manifest_digest'],
        'bound_hpl_sha256': manifest['bound_hpl_sha256'],
        'staging_table': manifest['staging_table'],
        'hop_output_rows': 5, 'verifier_rows': 5,
        'value_oracle': 'PASS', 'read_only': True,
        'final_write': False, 'verifier_role': 'etl_ai_trial_verifier',
        'verifier_image_sha256': p4_staging_verification.IMAGE_SHA256,
        'verifier_program_sha256':
        p4_staging_verification.DECIMAL_PROGRAM_SHA256,
    }
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    for changed in ({'verifier_rows': 4}, {'final_write': True},
                    {'verifier_program_sha256':
                     p4_staging_verification.CUSTOMER_PROGRAM_SHA256}):
        with pytest.raises(DomainError):
            p4_staging_verification.record(
                task['id'], task['worker_id'], task['epoch'],
                task['lease_token'], {**facts, **changed})
    receipt = p4_staging_verification.record(
        task['id'], task['worker_id'], task['epoch'],
        task['lease_token'], facts)
    assert receipt['status'] == 'STAGING_VERIFIED'
    assert receipt['external_result'] == 'UNKNOWN'
    with connect() as db:
        stored = db.execute('''SELECT verifier_profile,verifier_rows,evidence
            FROM execution_staging_verifications WHERE run_id=%s''',
            (prepared['run']['id'],)).fetchone()
        assert stored['verifier_profile'] == facts['profile']
        assert stored['verifier_rows'] == 5 and stored['evidence'] == facts
        assert db.execute('''SELECT count(*) n FROM execution_publication_attempts
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
    prepared['owner'].close()
    prepared['operator'].close()
