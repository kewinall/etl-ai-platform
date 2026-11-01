"""Approved P0 header-only source reaches a sealed, staging-only API Run."""
import os

import pytest
from app import p4_publication_attempt, p4_staging_verification
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_p4_p0_decimal_api_run import prepare_decimal_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def test_approved_zero_source_run_seals_exact_p0_bytes(
        review_project, tmp_path, admin, monkeypatch):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
                                   monkeypatch, 'CSV', variant='zero')
    manifest = prepared['bundle']['manifest']
    assert manifest['source_bindings'][0]['source_row_count'] == 0
    assert manifest['staging_only'] is True
    assert manifest['final_write_authorized'] is False
    with connect() as conn:
        assert conn.execute('''SELECT count(*) n FROM execution_staging_verifications
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
        assert conn.execute('''SELECT count(*) n FROM execution_publication_attempts
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
        assert conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
    prepared['owner'].close()
    prepared['operator'].close()


def test_zero_source_stage_passes_but_publication_is_refused(
        review_project, tmp_path, admin, monkeypatch):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
                                   monkeypatch, 'CSV', variant='zero')
    run, task, intent = (prepared[key] for key in ('run', 'task', 'intent'))
    manifest = prepared['bundle']['manifest']
    facts = {
        'profile': p4_staging_verification.ZERO_PROFILE,
        'run_id': run['id'], 'task_id': str(task['id']), 'epoch': task['epoch'],
        'intent_id': intent['intent_id'],
        'staging_manifest_digest': manifest['manifest_digest'],
        'bound_hpl_sha256': manifest['bound_hpl_sha256'],
        'staging_table': manifest['staging_table'],
        'hop_output_rows': 0, 'verifier_rows': 0, 'value_oracle': 'PASS',
        'read_only': True, 'final_write': False,
        'verifier_role': 'etl_ai_trial_verifier',
        'verifier_image_sha256': p4_staging_verification.IMAGE_SHA256,
        'verifier_program_sha256': p4_staging_verification.ZERO_PROGRAM_SHA256,
    }
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    p4_staging_verification.record(task['id'], task['worker_id'], task['epoch'],
                                   task['lease_token'], facts)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    with pytest.raises(DomainError) as refusal:
        p4_publication_attempt.reserve_once(
            task['id'], task['worker_id'], task['epoch'], task['lease_token'])
    assert refusal.value.code == 'P4_PUBLICATION_CONTRACT_INVALID'
    with connect() as conn:
        assert conn.execute('''SELECT count(*) n FROM execution_publication_attempts
            WHERE run_id=%s''', (run['id'],)).fetchone()['n'] == 0
        assert conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()['n'] == 0
    prepared['owner'].close()
    prepared['operator'].close()
