"""A real approved customer Run may reserve exactly one two-row publication."""
import os

import pytest
from app import p4_final_verification, p4_publication_attempt, p4_staging_verification
from app.contracts import DomainError, digest
from app.db import connect
from test_auth import admin, auth_env
from test_p4_p0_customer_api_run import prepare_customer_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def reserved_customer_run(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared = prepare_customer_run(review_project, tmp_path, admin,
                                    monkeypatch, fmt)
    run, task, intent = (prepared[key] for key in ('run', 'task', 'intent'))
    manifest = prepared['bundle']['manifest']
    facts = {
        'profile': p4_staging_verification.CUSTOMER_PROFILE,
        'run_id': run['id'], 'task_id': str(task['id']), 'epoch': task['epoch'],
        'intent_id': intent['intent_id'],
        'staging_manifest_digest': manifest['manifest_digest'],
        'bound_hpl_sha256': manifest['bound_hpl_sha256'],
        'staging_table': manifest['staging_table'],
        'hop_output_rows': 2, 'verifier_rows': 2, 'value_oracle': 'PASS',
        'read_only': True, 'final_write': False,
        'verifier_role': 'etl_ai_trial_verifier',
        'verifier_image_sha256': p4_staging_verification.IMAGE_SHA256,
        'verifier_program_sha256': p4_staging_verification.CUSTOMER_PROGRAM_SHA256,
    }
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    p4_staging_verification.record(task['id'], task['worker_id'], task['epoch'],
                                   task['lease_token'], facts)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    outcome = p4_publication_attempt.reserve_once(
        task['id'], task['worker_id'], task['epoch'], task['lease_token'])
    return prepared, run, task, outcome


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_customer_run_reserves_one_immutable_two_row_attempt(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared, run, task, outcome = reserved_customer_run(
        review_project, tmp_path, admin, monkeypatch, fmt)
    assert outcome['contract']['profile'] == p4_staging_verification.CUSTOMER_PROFILE
    assert outcome['contract']['expected_rows'] == 2
    assert outcome['contract']['target_schema'] == 'etl_ai_p4_customer'
    assert outcome['contract']['target_table'] == 'region_counts'
    assert outcome['external_result'] == 'UNKNOWN'
    with connect() as conn:
        row = conn.execute('''SELECT * FROM execution_publication_attempts
            WHERE run_id=%s''', (run['id'],)).fetchone()
        assert row['contract'] == outcome['contract']
        assert row['contract_digest'] == digest(row['contract'])
        assert row['expected_rows'] == 2
        assert conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()['n'] == 0
    with pytest.raises(DomainError) as duplicate:
        p4_publication_attempt.reserve_once(
            task['id'], task['worker_id'], task['epoch'], task['lease_token'])
    assert duplicate.value.code == 'P4_PUBLICATION_ATTEMPT_EXISTS'
    prepared['owner'].close()
    prepared['operator'].close()


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_customer_final_receipt_is_two_row_read_only_and_immutable(
        review_project, tmp_path, admin, monkeypatch, fmt):
    prepared, run, task, reservation = reserved_customer_run(
        review_project, tmp_path, admin, monkeypatch, fmt)
    contract = reservation['contract']
    evidence = {
        'profile': contract['profile'], 'project_id': contract['project_id'],
        'run_id': contract['run_id'], 'task_id': contract['task_id'],
        'epoch': contract['epoch'], 'intent_id': contract['intent_id'],
        'contract_digest': reservation['contract_digest'],
        'staging_evidence_digest': contract['staging_evidence_digest'],
        'batch_key': contract['batch_key'], 'scope_key': contract['scope_key'],
        'target_schema': contract['target_schema'],
        'target_table': contract['target_table'],
        'expected_rows': 2, 'final_rows': 2, 'ledger_rows': 1,
        'verdict': 'PASS', 'read_only': True,
        'verifier_role': 'etl_ai_trial_verifier',
        'verifier_image_sha256': p4_final_verification.IMAGE_SHA256,
        'verifier_program_sha256': p4_final_verification.CUSTOMER_PROGRAM_SHA256,
        'writer_ack': 'COMMIT_ACKNOWLEDGED', 'external_result': 'UNKNOWN',
        'automatic_replay': False,
    }
    monkeypatch.setenv('ETL_AI_P4_FINAL_RECEIPT', 'enabled')
    for tamper in ({'final_rows': 1}, {'target_table': 'copied'},
                   {'verifier_program_sha256': p4_final_verification.RUNTIME_PROGRAM_SHA256},
                   {'read_only': False}):
        with pytest.raises(DomainError):
            p4_final_verification.record(
                task['id'], task['worker_id'], task['epoch'], task['lease_token'],
                {**evidence, **tamper})
    result = p4_final_verification.record(
        task['id'], task['worker_id'], task['epoch'], task['lease_token'], evidence)
    assert result['status'] == 'FINAL_VERIFIED'
    assert result['external_result'] == 'UNKNOWN'
    with connect() as conn:
        row = conn.execute('''SELECT * FROM execution_final_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()
        assert row['verifier_profile'] == contract['profile']
        assert row['final_rows'] == 2 and row['ledger_rows'] == 1
        assert row['evidence_digest'] == digest(evidence)
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'RUNNING'
    with pytest.raises(DomainError) as duplicate:
        p4_final_verification.record(
            task['id'], task['worker_id'], task['epoch'], task['lease_token'],
            evidence)
    assert duplicate.value.code == 'P4_FINAL_ALREADY_RECORDED'
    prepared['owner'].close()
    prepared['operator'].close()
