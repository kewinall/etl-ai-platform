"""A real approved customer Run may reserve exactly one two-row publication."""
import os

import pytest
from app import p4_publication_attempt, p4_staging_verification
from app.contracts import DomainError, digest
from app.db import connect
from test_auth import admin, auth_env
from test_p4_p0_customer_api_run import prepare_customer_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_customer_run_reserves_one_immutable_two_row_attempt(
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
