"""One immutable independent staging observation, without final publication."""
import os

import psycopg
import pytest
from app import p4_staging_verification as verification
from app.contracts import DomainError, digest
from app.db import connect
from app.p4_publication_contract import synthetic_contract
from test_auth import admin, auth_env
from test_p4_staging_attempt import consumed, invoke
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def evidence(run, task, attempt, bundle):
    return {'profile': verification.PROFILE, 'run_id': run['id'],
            'task_id': str(task['id']), 'epoch': task['epoch'],
            'intent_id': attempt['intent_id'],
            'staging_manifest_digest': bundle['manifest']['manifest_digest'],
            'bound_hpl_sha256': bundle['manifest']['bound_hpl_sha256'],
            'staging_table': bundle['manifest']['staging_table'],
            'hop_output_rows': 1, 'verifier_rows': 1,
            'value_oracle': 'PASS', 'read_only': True, 'final_write': False,
            'verifier_role': 'etl_ai_p0_verifier',
            'verifier_image_sha256': verification.IMAGE_SHA256,
            'verifier_program_sha256': verification.PROGRAM_SHA256}


def setup(review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, intent = consumed(review_project, tmp_path, admin,
                                           monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    bundle = invoke(task)
    return run, task, intent, bundle


def record(task, facts):
    return verification.record(task['id'], task['worker_id'], task['epoch'],
                               task['lease_token'], facts)


def test_verifier_receipt_is_immutable_and_atomic(review_project, tmp_path,
                                                  admin, monkeypatch):
    run, task, intent, bundle = setup(review_project, tmp_path, admin, monkeypatch)
    facts = evidence(run, task, intent, bundle)
    with pytest.raises(DomainError) as disabled:
        record(task, facts)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    receipt = record(task, facts)
    assert receipt['status'] == 'STAGING_VERIFIED'
    assert receipt['external_result'] == 'UNKNOWN'
    assert receipt['final_write'] is False
    assert receipt['evidence_digest'] == digest(facts)
    with connect() as conn:
        stored = conn.execute('''SELECT * FROM execution_staging_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()
        assert stored['verifier_profile'] == verification.PROFILE
        assert stored['evidence'] == facts and stored['evidence_digest'] == digest(facts)
        assert stored['hop_output_rows'] == stored['verifier_rows'] == 1
        plan = conn.execute('SELECT * FROM execution_publication_plans WHERE run_id=%s',
                            (run['id'],)).fetchone()
        attempt_row = conn.execute('SELECT * FROM execution_staging_attempts WHERE run_id=%s',
                                   (run['id'],)).fetchone()
        publication = synthetic_contract(plan, attempt_row, stored)
        assert publication['batch_key'] == run['id']
        assert publication['scope_key'] == plan['scope_digest']
        assert publication['staging_evidence_digest'] == receipt['evidence_digest']
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_staging_verified'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_staging_verified'").fetchone()['n'] == 1
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'RUNNING'
    with pytest.raises(DomainError) as repeated:
        record(task, facts)
    assert repeated.value.code == 'P4_VERIFICATION_ALREADY_RECORDED'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_staging_verifications WHERE run_id=%s',
                     (run['id'],))


def test_verifier_receipt_fences_scope_lease_and_false_pass(review_project,
                                                            tmp_path, admin, monkeypatch):
    run, task, intent, bundle = setup(review_project, tmp_path, admin, monkeypatch)
    facts = evidence(run, task, intent, bundle)
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    for changed in ({'verifier_rows': 2}, {'read_only': False},
                    {'final_write': True}, {'verifier_program_sha256': '0' * 64},
                    {'staging_manifest_digest': '0' * 64},
                    {'staging_table': 'stg_' + '0' * 32}):
        with pytest.raises(DomainError):
            record(task, {**facts, **changed})
    with pytest.raises(DomainError) as wrong_lease:
        verification.record(task['id'], task['worker_id'], task['epoch'],
                            'wrong', facts)
    assert wrong_lease.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",
                     (task['id'],))
    with pytest.raises(DomainError) as expired:
        record(task, facts)
    assert expired.value.code == 'WORKER_FENCED'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_staging_verifications').fetchone()['n'] == 0


def test_verifier_audit_failure_rolls_back_receipt(review_project, tmp_path,
                                                   admin, monkeypatch):
    run, task, intent, bundle = setup(review_project, tmp_path, admin, monkeypatch)
    facts = evidence(run, task, intent, bundle)
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    monkeypatch.setattr(verification, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        record(task, facts)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_staging_verifications').fetchone()['n'] == 0


def test_runtime_receipt_binds_dedicated_verifier_to_immutable_stage(
        review_project, tmp_path, admin, monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUNTIME_STAGE', 'enabled')
    run, task, intent, bundle = setup(review_project, tmp_path, admin, monkeypatch)
    assert bundle['manifest']['staging_schema'] == 'etl_ai_p4_stage'
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    facts = evidence(run, task, intent, bundle)
    with pytest.raises(DomainError) as p0_role:
        record(task, facts)
    assert p0_role.value.code == 'P4_VERIFIER_EVIDENCE_INVALID'
    facts.update(verifier_role='etl_ai_trial_verifier',
                 verifier_program_sha256=verification.RUNTIME_PROGRAM_SHA256)
    with pytest.raises(DomainError) as mixed_role:
        record(task, {**facts, 'verifier_program_sha256': verification.PROGRAM_SHA256})
    assert mixed_role.value.code == 'P4_VERIFIER_EVIDENCE_INVALID'
    receipt = record(task, facts)
    assert receipt['status'] == 'STAGING_VERIFIED'
    with connect() as conn:
        stored = conn.execute('''SELECT verifier_program_sha256,evidence
            FROM execution_staging_verifications WHERE run_id=%s''',
            (run['id'],)).fetchone()
        assert stored['verifier_program_sha256'] == verification.RUNTIME_PROGRAM_SHA256
        assert stored['evidence'] == facts
