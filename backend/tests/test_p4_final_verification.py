"""Durable final proof is unique, fenced and never changes the queue outcome."""
import os

import psycopg
import pytest
from app import p4_final_verification
from app.contracts import DomainError, digest
from app.db import connect
from test_auth import admin, auth_env
from test_p4_publication_attempt import reserve, verified
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def facts(reservation, *, ack='COMMIT_ACKNOWLEDGED'):
    contract = reservation['contract']
    return {
        'profile': contract['profile'], 'project_id': contract['project_id'],
        'run_id': contract['run_id'], 'task_id': contract['task_id'],
        'epoch': contract['epoch'], 'intent_id': contract['intent_id'],
        'contract_digest': reservation['contract_digest'],
        'staging_evidence_digest': contract['staging_evidence_digest'],
        'batch_key': contract['batch_key'], 'scope_key': contract['scope_key'],
        'target_schema': contract['target_schema'],
        'target_table': contract['target_table'],
        'expected_rows': contract['expected_rows'],
        'final_rows': 1, 'ledger_rows': 1, 'verdict': 'PASS',
        'read_only': True, 'verifier_role': 'etl_ai_p0_verifier',
        'verifier_image_sha256': p4_final_verification.IMAGE_SHA256,
        'verifier_program_sha256': p4_final_verification.PROGRAM_SHA256,
        'writer_ack': ack, 'external_result': 'UNKNOWN',
        'automatic_replay': False,
    }


def prepared(review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, _, _, _ = verified(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    reservation = reserve(task)
    return run, task, reservation


def save(task, evidence):
    return p4_final_verification.record(
        task['id'], task['worker_id'], task['epoch'], task['lease_token'], evidence)


def test_final_receipt_is_immutable_and_keeps_unknown(
        review_project, tmp_path, admin, monkeypatch):
    run, task, reservation = prepared(review_project, tmp_path, admin, monkeypatch)
    evidence = facts(reservation)
    with pytest.raises(DomainError) as disabled:
        save(task, evidence)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_FINAL_RECEIPT', 'enabled')
    receipt = save(task, evidence)
    assert receipt == {'status': 'FINAL_VERIFIED', 'run_id': run['id'],
                       'task_id': str(task['id']), 'epoch': task['epoch'],
                       'evidence_digest': digest(evidence),
                       'external_result': 'UNKNOWN', 'automatic_replay': False}
    with connect() as conn:
        row = conn.execute('SELECT * FROM execution_final_verifications WHERE run_id=%s',
                           (run['id'],)).fetchone()
        assert row['evidence'] == evidence
        assert row['contract_digest'] == reservation['contract_digest']
        assert row['external_result'] == 'UNKNOWN'
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'RUNNING'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_final_verified'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_final_verified'").fetchone()['n'] == 1
    with pytest.raises(DomainError) as repeated:
        save(task, evidence)
    assert repeated.value.code == 'P4_FINAL_ALREADY_RECORDED'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_final_verifications WHERE run_id=%s',
                     (run['id'],))


def test_final_receipt_rejects_tamper_and_stale_worker(
        review_project, tmp_path, admin, monkeypatch):
    _, task, reservation = prepared(review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_FINAL_RECEIPT', 'enabled')
    good = facts(reservation, ack='UNKNOWN')
    for key, value in (('scope_key', '0' * 64), ('contract_digest', '0' * 64),
                       ('final_rows', 0), ('ledger_rows', 2),
                       ('verifier_role', 'etl_ai_p0_runner'),
                       ('read_only', False), ('external_result', 'COMMITTED')):
        with pytest.raises(DomainError):
            save(task, {**good, key: value})
    with pytest.raises(DomainError) as fenced:
        p4_final_verification.record(task['id'], task['worker_id'], task['epoch'],
                                     'x' * 44, good)
    assert fenced.value.code == 'WORKER_FENCED'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_final_verifications').fetchone()['n'] == 0
    assert save(task, good)['status'] == 'FINAL_VERIFIED'


def test_final_receipt_and_audit_roll_back_together(
        review_project, tmp_path, admin, monkeypatch):
    _, task, reservation = prepared(review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_FINAL_RECEIPT', 'enabled')
    monkeypatch.setattr(p4_final_verification, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        save(task, facts(reservation))
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_final_verifications').fetchone()['n'] == 0
