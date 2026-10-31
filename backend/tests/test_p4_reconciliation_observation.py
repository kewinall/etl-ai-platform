"""UNKNOWN closure requires a fresh trusted observation and human command."""
import os
from uuid import UUID, uuid4

import psycopg
import pytest
from app import p4_final_verification, p4_reconciliation, queue
from app.contracts import DomainError, digest
from app.db import connect
from psycopg.types.json import Jsonb
from test_auth import admin, auth_env
from test_p4_final_verification import facts
from test_p4_reconciliation_request import prepared
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def setup(review_project, tmp_path, admin, monkeypatch, *, save_final=True):
    owner, operator, run, task, route = prepared(
        review_project, tmp_path, admin, monkeypatch)
    with connect() as conn:
        attempt = conn.execute('''SELECT contract,contract_digest
            FROM execution_publication_attempts WHERE task_id=%s''',
            (task['id'],)).fetchone()
    if save_final:
        monkeypatch.setenv('ETL_AI_P4_FINAL_RECEIPT', 'enabled')
        receipt = p4_final_verification.record(
            task['id'], task['worker_id'], task['epoch'], task['lease_token'],
            facts(attempt, ack='UNKNOWN'))
        assert receipt['status'] == 'FINAL_VERIFIED'
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' "
                     'WHERE id=%s', (task['id'],))
    requested = operator.post(route, json={'reason': '外部結果不明，申請人工核對。'},
                              headers={'Idempotency-Key': 'request-observation'})
    assert requested.status_code == 201, requested.text
    monkeypatch.setenv('ETL_AI_P4_RECONCILE_OBSERVER', 'enabled')
    scope = p4_reconciliation.observation_scope(task['id'])
    assert scope['staging_schema'] == 'etl_ai_p4_trial'
    evidence = {**{key: value for key, value in scope.items()
                   if key != 'staging_schema'},
                'verifier_image_sha256': p4_final_verification.IMAGE_SHA256,
                'verifier_program_sha256': p4_final_verification.PROGRAM_SHA256,
                'final_rows': 1, 'ledger_rows': 1, 'read_only': True,
                'verdict': 'VERIFIED_COMMITTED',
                'writer_container_name': 'etl-ai-p4-final-' + task['id'].hex,
                'writer_process_state': 'ABSENT',
                'automatic_replay': False}
    return owner, operator, run, task, route, evidence


def confirm(operator, route, evidence, *, key='confirm-committed', proof_id=None):
    if proof_id is None:
        proof_id = operator.get(route).json().get('proof_id') or str(uuid4())
    return operator.post(route + '/confirm', json={
        'proof_id': proof_id, 'proof_digest': digest(evidence),
        'reason': '獨立核對 final 與 ledger 各一筆，確認結案。'},
        headers={'Idempotency-Key': key})


def test_fresh_observation_and_human_confirm_release_only_committed(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _run, task, route, evidence = setup(
        review_project, tmp_path, admin, monkeypatch)
    before = confirm(operator, route, evidence, key='no-proof')
    assert before.status_code == 409
    assert before.json()['error']['code'] == 'P4_RECONCILIATION_PROOF_REQUIRED'
    observed = p4_reconciliation.record_observation(task['id'], evidence)
    assert observed['evidence_digest'] == digest(evidence)
    assert observed['task_status'] == 'UNKNOWN'
    detail = operator.get(route).json()
    assert detail['status'] == 'VERIFIED_COMMITTED'
    assert detail['proof_digest'] == digest(evidence)
    mismatch = operator.post(route + '/confirm', json={
        'proof_id': observed['proof_id'], 'proof_digest': '0' * 64,
        'reason': '核對摘要不一致，應阻擋結案。'},
        headers={'Idempotency-Key': 'wrong-proof'})
    assert mismatch.status_code == 409
    closed = confirm(operator, route, evidence)
    assert closed.status_code == 200, closed.text
    assert closed.json() == {'status': 'SUCCEEDED',
                             'external_result': 'VERIFIED_COMMITTED',
                             'proof_id': observed['proof_id'],
                             'proof_digest': digest(evidence),
                             'automatic_replay': False}
    assert confirm(operator, route, evidence).json() == closed.json()
    with connect() as conn:
        row = conn.execute('''SELECT status,epoch,lease_digest,reconciliation
            FROM queue_tasks WHERE id=%s''', (task['id'],)).fetchone()
        assert row['status'] == 'SUCCEEDED'
        assert row['epoch'] == task['epoch'] + 1
        assert row['lease_digest'] is None
        assert row['reconciliation']
        proof = conn.execute('''SELECT * FROM execution_reconciliation_observations
            WHERE task_id=%s''', (task['id'],)).fetchone()
        assert proof['evidence'] == evidence
        assert proof['evidence_digest'] == digest(evidence)
        for kind in ('p4_reconciliation_observed', 'p4_reconciliation_committed'):
            assert conn.execute('SELECT count(*) n FROM audit_events WHERE kind=%s',
                                (kind,)).fetchone()['n'] == 1
            assert conn.execute('''SELECT count(*) n FROM outbox o
                JOIN audit_events a ON a.id=o.event_id WHERE a.kind=%s''',
                (kind,)).fetchone()['n'] == 1
    with pytest.raises(DomainError) as fenced:
        queue.worker_update(task['id'], task['worker_id'], task['epoch'],
                            task['lease_token'])
    assert fenced.value.code == 'WORKER_FENCED'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_reconciliation_observations WHERE task_id=%s',
                     (task['id'],))
    owner.close()
    operator.close()


def test_observation_rejects_scope_tamper_and_stale_proof(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _, task, route, evidence = setup(
        review_project, tmp_path, admin, monkeypatch)
    for key, value in (('scope_key', '0' * 64), ('request_id', str(uuid4())),
                       ('epoch', task['epoch'] + 1), ('final_rows', 0),
                       ('verdict', 'VERIFIED_ABSENT'),
                       ('writer_process_state', 'RUNNING'),
                       ('verifier_program_sha256', '0' * 64)):
        with pytest.raises(DomainError) as wrong:
            p4_reconciliation.record_observation(task['id'], {**evidence, key: value})
        assert wrong.value.code == 'P4_OBSERVATION_INVALID'
    with connect() as conn:
        stale_id = uuid4()
        conn.execute('''INSERT INTO execution_reconciliation_observations
            (id,request_id,project_id,run_id,task_id,intent_id,epoch,worker_id,
             contract_digest,evidence,evidence_digest,observed_at,verdict)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                now()-interval '6 minutes','VERIFIED_COMMITTED')''',
            (stale_id, UUID(evidence['request_id']), UUID(evidence['project_id']),
             UUID(evidence['run_id']), task['id'], UUID(evidence['intent_id']),
             evidence['epoch'], UUID(evidence['worker_id']),
             evidence['contract_digest'], Jsonb(evidence), digest(evidence)))
    assert operator.get(route).json()['status'] == 'AWAITING_EXTERNAL_PROOF'
    assert confirm(operator, route, evidence, proof_id=str(stale_id)).json()['error']['code'] == (
        'P4_RECONCILIATION_PROOF_REQUIRED')
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'UNKNOWN'
    renewed = p4_reconciliation.record_observation(task['id'], evidence)
    assert renewed['proof_id'] != str(stale_id)
    assert p4_reconciliation.record_observation(task['id'], evidence) == renewed
    assert confirm(operator, route, evidence, proof_id=str(stale_id)).status_code == 409
    assert confirm(operator, route, evidence, proof_id=renewed['proof_id']).status_code == 200
    owner.close()
    operator.close()


def test_observer_gate_and_transaction_rollback(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _, task, route, evidence = setup(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.delenv('ETL_AI_P4_RECONCILE_OBSERVER')
    with pytest.raises(DomainError) as disabled:
        p4_reconciliation.record_observation(task['id'], evidence)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_RECONCILE_OBSERVER', 'enabled')
    original = p4_reconciliation.emit
    monkeypatch.setattr(p4_reconciliation, 'emit', lambda *_a, **_k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        p4_reconciliation.record_observation(task['id'], evidence)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_reconciliation_observations').fetchone()['n'] == 0
    monkeypatch.setattr(p4_reconciliation, 'emit', original)
    p4_reconciliation.record_observation(task['id'], evidence)
    monkeypatch.setattr(p4_reconciliation, 'emit', lambda *_a, **_k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        confirm(operator, route, evidence)
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'UNKNOWN'
    owner.close()
    operator.close()


def test_commit_can_be_reobserved_after_original_receipt_was_lost(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _, task, route, evidence = setup(
        review_project, tmp_path, admin, monkeypatch, save_final=False)
    assert evidence['final_evidence_digest'] is None
    with connect() as conn:
        assert conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE task_id=%s''', (task['id'],)).fetchone()['n'] == 0
    proof = p4_reconciliation.record_observation(task['id'], evidence)
    assert proof['status'] == 'VERIFIED_COMMITTED'
    assert confirm(operator, route, evidence, proof_id=proof['proof_id']).status_code == 200
    owner.close()
    operator.close()


def test_fenced_absence_requires_exact_proof_and_human_failure_closure(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _, task, route, committed = setup(
        review_project, tmp_path, admin, monkeypatch, save_final=False)
    absent = {**committed, 'verdict': 'VERIFIED_ABSENT',
              'final_rows': 0, 'ledger_rows': 0,
              'verifier_program_sha256':
                  p4_reconciliation.ABSENT_PROGRAM_SHA256,
              'fence_program_sha256':
                  p4_reconciliation.FENCE_PROGRAM_SHA256,
              'fenced': True}
    for change in ({'fenced': False}, {'scope_key': '0' * 64},
                   {'fence_program_sha256': '0' * 64},
                   {'verifier_program_sha256': '0' * 64},
                   {'final_rows': 1}):
        with pytest.raises(DomainError) as wrong:
            p4_reconciliation.record_observation(
                task['id'], {**absent, **change})
        assert wrong.value.code == 'P4_OBSERVATION_INVALID'
    with pytest.raises(DomainError) as unfenced:
        p4_reconciliation.record_observation(
            task['id'], {key: value for key, value in absent.items()
                         if key not in {'fenced', 'fence_program_sha256'}})
    assert unfenced.value.code == 'P4_OBSERVATION_INVALID'
    result = p4_reconciliation.record_observation(task['id'], absent)
    assert result['status'] == 'VERIFIED_ABSENT'
    assert p4_reconciliation.record_observation(task['id'], absent) == result
    detail = operator.get(route).json()
    assert detail['status'] == 'VERIFIED_ABSENT'
    assert detail['task_status'] == 'UNKNOWN'
    wrong_digest = operator.post(route + '/confirm', json={
        'proof_id': result['proof_id'], 'proof_digest': '0' * 64,
        'reason': '摘要不符，不得結束失聯工作。'},
        headers={'Idempotency-Key': 'absent-wrong-digest'})
    assert wrong_digest.status_code == 409
    closed = operator.post(route + '/confirm', json={
        'proof_id': result['proof_id'], 'proof_digest': digest(absent),
        'reason': '已核對永久封鎖及資料庫零列，確認失敗結案。'},
        headers={'Idempotency-Key': 'absent-confirm'})
    assert closed.status_code == 200, closed.text
    assert closed.json()['status'] == 'FAILED'
    assert closed.json()['external_result'] == 'VERIFIED_ABSENT'
    assert closed.json()['automatic_replay'] is False
    with connect() as conn:
        row = conn.execute('''SELECT status,epoch,lease_digest FROM queue_tasks
            WHERE id=%s''', (task['id'],)).fetchone()
        assert row['status'] == 'FAILED'
        assert row['epoch'] == task['epoch'] + 1
        assert row['lease_digest'] is None
        assert conn.execute('''SELECT COUNT(*) n FROM execution_reconciliation_observations
            WHERE task_id=%s AND verdict='VERIFIED_ABSENT' ''',
            (task['id'],)).fetchone()['n'] == 1
    with pytest.raises(DomainError) as fenced:
        queue.worker_update(task['id'], task['worker_id'], task['epoch'],
                            task['lease_token'])
    assert fenced.value.code == 'WORKER_FENCED'
    owner.close()
    operator.close()
