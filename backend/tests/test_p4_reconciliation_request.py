"""Human investigation request retains the UNKNOWN task and HOP slot."""
import os
from uuid import uuid4

import psycopg
import pytest
from app import p4_reconciliation
from app.db import connect
from test_auth import admin, auth_env
from test_p4_publication_attempt import reserve, verified
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def prepared(review_project, tmp_path, admin, monkeypatch):
    owner, operator, base, run, task, _, _, _ = verified(
        review_project, tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_PUBLICATION_ATTEMPT', 'enabled')
    assert reserve(task)['status'] == 'PUBLICATION_ATTEMPT_RESERVED'
    route = base + f'/queue/{task["id"]}/reconciliation-p4'
    return owner, operator, run, task, route


def test_request_keeps_unknown_slot_immutable_and_idempotent(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, run, task, route = prepared(
        review_project, tmp_path, admin, monkeypatch)
    reason = '外部結果不明，請獨立核對。'
    premature = operator.post(route, json={'reason': reason},
                              headers={'Idempotency-Key': 'p4-reconcile-1'})
    assert premature.status_code == 409
    assert premature.json()['error']['code'] == 'P4_RECONCILIATION_NOT_UNKNOWN'
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' "
                     'WHERE id=%s', (task['id'],))
    created = operator.post(route, json={'reason': reason},
                            headers={'Idempotency-Key': 'p4-reconcile-1'})
    assert created.status_code == 201, created.text
    value = created.json()
    assert value['run_id'] == run['id']
    assert value['task_id'] == str(task['id'])
    assert value['task_status'] == 'UNKNOWN'
    assert value['status'] == 'AWAITING_EXTERNAL_PROOF'
    assert value['automatic_replay'] is False
    assert operator.post(route, json={'reason': reason},
                         headers={'Idempotency-Key': 'p4-reconcile-1'}).json() == value
    mismatch = operator.post(route, json={'reason': reason + ' 再次確認。'},
                             headers={'Idempotency-Key': 'p4-reconcile-1'})
    assert mismatch.status_code == 409
    assert mismatch.json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    duplicate = operator.post(route, json={'reason': reason},
                              headers={'Idempotency-Key': 'p4-reconcile-2'})
    assert duplicate.status_code == 409
    assert duplicate.json()['error']['code'] == 'P4_RECONCILIATION_ALREADY_REQUESTED'
    detail = operator.get(route)
    assert detail.status_code == 200
    assert detail.json()['request_id'] == value['request_id']
    assert detail.json()['reason'] == reason
    with connect() as conn:
        row = conn.execute('''SELECT * FROM execution_reconciliation_requests
            WHERE task_id=%s''', (task['id'],)).fetchone()
        assert str(row['id']) == value['request_id']
        assert row['run_id'] == task['run_id']
        assert row['worker_id'] == task['worker_id']
        assert row['epoch'] == task['epoch']
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'UNKNOWN'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_reconciliation_requested'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_reconciliation_requested'").fetchone()['n'] == 1
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_reconciliation_requests WHERE task_id=%s',
                     (task['id'],))
    owner.close()
    operator.close()


def test_request_rejects_wrong_project_role_and_missing_key(
        review_project, tmp_path, admin, monkeypatch):
    owner, operator, _, task, route = prepared(
        review_project, tmp_path, admin, monkeypatch)
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' "
                     'WHERE id=%s', (task['id'],))
    reason = '外部結果不明，請獨立核對。'
    assert operator.post(route, json={'reason': reason},
                         headers={'Idempotency-Key': ''}).json()['error']['code'] == (
        'IDEMPOTENCY_KEY_REQUIRED')
    wrong_project = route.replace('/projects/' + str(task['project_id']),
                                  '/projects/' + str(uuid4()))
    assert operator.post(wrong_project, json={'reason': reason},
                         headers={'Idempotency-Key': 'wrong-project'}).status_code == 404
    denied = owner.post(route, json={'reason': reason},
                        headers={'Idempotency-Key': 'owner-not-operator'})
    assert denied.status_code == 403
    assert owner.get(route).status_code == 403
    assert operator.post(route, json={'reason': ' ' * 12},
                         headers={'Idempotency-Key': 'blank'}).status_code == 422
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_reconciliation_requests').fetchone()['n'] == 0
    owner.close()
    operator.close()


def test_request_and_expiry_roll_back_when_audit_fails(
        review_project, tmp_path, admin, monkeypatch):
    _, operator, _, task, route = prepared(
        review_project, tmp_path, admin, monkeypatch)
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' "
                     'WHERE id=%s', (task['id'],))
    monkeypatch.setattr(p4_reconciliation, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        operator.post(route, json={'reason': '外部結果不明，請獨立核對。'},
                      headers={'Idempotency-Key': 'audit-failure'})
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_reconciliation_requests').fetchone()['n'] == 0
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (task['id'],)).fetchone()['status'] == 'RUNNING'
    operator.close()
