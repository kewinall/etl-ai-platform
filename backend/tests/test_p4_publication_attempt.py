"""One durable, fenced final/ledger attempt after a verified staging Run."""
import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from app import p4_publication_attempt, p4_staging_verification
from app.contracts import DomainError, digest
from app.db import connect
from test_auth import admin, auth_env
from test_p4_staging_attempt import consumed, invoke
from test_p4_staging_verification import evidence
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def verified(review_project, tmp_path, admin, monkeypatch):
    owner, operator, base, run, task, intent = consumed(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    bundle = invoke(task)
    monkeypatch.setenv('ETL_AI_P4_STAGE_RECEIPT', 'enabled')
    receipt = p4_staging_verification.record(
        task['id'], task['worker_id'], task['epoch'], task['lease_token'],
        evidence(run, task, intent, bundle))
    assert receipt['status'] == 'STAGING_VERIFIED'
    return owner, operator, base, run, task, intent, bundle, receipt


def reserve(task):
    return p4_publication_attempt.reserve_once(
        task['id'], task['worker_id'], task['epoch'], task['lease_token'])


def test_attempt_requires_flag_and_records_one_immutable_unknown(
        review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, intent, _, receipt = verified(
        review_project, tmp_path, admin, monkeypatch)
    with pytest.raises(DomainError) as disabled:
        reserve(task)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    outcome = reserve(task)
    assert outcome['status'] == 'PUBLICATION_ATTEMPT_RESERVED'
    assert outcome['intent_id'] == intent['intent_id']
    assert outcome['run_id'] == run['id']
    assert outcome['external_result'] == 'UNKNOWN'
    assert outcome['final_write'] is False and outcome['automatic_replay'] is False
    with connect() as conn:
        row = conn.execute('SELECT * FROM execution_publication_attempts WHERE run_id=%s',
                           (run['id'],)).fetchone()
        assert row['contract_digest'] == digest(row['contract'])
        assert outcome['contract'] == row['contract']
        assert row['contract']['staging_evidence_digest'] == receipt['evidence_digest']
        assert row['contract']['batch_key'] == run['id']
        assert row['contract']['scope_key'] == row['scope_digest']
        assert row['expected_rows'] == 1 and row['external_result'] == 'UNKNOWN'
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'RUNNING'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_publication_attempt_started'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_publication_attempt_started'").fetchone()['n'] == 1
    with pytest.raises(DomainError) as repeated:
        reserve(task)
    assert repeated.value.code == 'P4_PUBLICATION_ATTEMPT_EXISTS'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_publication_attempts WHERE run_id=%s',
                     (run['id'],))


def test_attempt_rejects_missing_staging_receipt(review_project, tmp_path,
                                                 admin, monkeypatch):
    _, _, _, run, task, _ = consumed(review_project, tmp_path, admin,
                                    monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    invoke(task)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    with pytest.raises(DomainError) as missing:
        reserve(task)
    assert missing.value.code == 'P4_STAGING_VERIFICATION_REQUIRED'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_publication_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 0


def test_attempt_fences_pause_lease_and_revocation(
        review_project, tmp_path, admin, monkeypatch):
    owner, _, base, run, task, _, _, _ = verified(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    with pytest.raises(DomainError) as wrong:
        p4_publication_attempt.reserve_once(
            task['id'], task['worker_id'], task['epoch'], 'wrong')
    assert wrong.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=true')
    with pytest.raises(DomainError) as paused:
        reserve(task)
    assert paused.value.code == 'EXECUTION_PAUSED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=false')
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",
                     (task['id'],))
    with pytest.raises(DomainError) as stale:
        reserve(task)
    assert stale.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute('UPDATE queue_tasks SET heartbeat_at=now() WHERE id=%s',
                     (task['id'],))
    route = base + f'/environments/{run["environment_id"]}/connections/{run["connection_id"]}/revoke'
    revoked = owner.post(route, json={}, headers={'If-Match': '"2"'})
    assert revoked.status_code == 200, revoked.text
    with pytest.raises(DomainError):
        reserve(task)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_publication_attempts').fetchone()['n'] == 0


def test_parallel_reservation_and_audit_failure_never_double_start(
        review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, _, _, _ = verified(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reserve, task) for _ in range(2)]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result()['status'])
            except DomainError as error:
                outcomes.append(error.code)
    assert sorted(outcomes) == ['P4_PUBLICATION_ATTEMPT_EXISTS',
                                'PUBLICATION_ATTEMPT_RESERVED']
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_publication_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 1


def test_audit_failure_rolls_back_attempt(review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, _, _, _ = verified(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    monkeypatch.setattr(p4_publication_attempt, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        reserve(task)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_publication_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 0
