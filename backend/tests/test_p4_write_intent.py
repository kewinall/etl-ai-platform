import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from app import p4_write_intent, queue
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_p4_queue_binding import ready
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def claimed_run(review_project, tmp_path, admin, monkeypatch):
    _, owner, operator, _, base, run, body = ready(review_project, tmp_path,
                                                    admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    task = operator.post(base + '/queue', json=body).json()
    claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
    assert str(claimed['id']) == task['id']
    return owner, operator, base, run, claimed


def invoke(claimed):
    return p4_write_intent.begin_write(claimed['id'], claimed['worker_id'],
                                       claimed['epoch'], claimed['lease_token'])


def test_write_intent_consumes_once_and_remains_unknown(review_project, tmp_path,
                                                       admin, monkeypatch):
    _, _, _, run, claimed = claimed_run(review_project, tmp_path, admin,
                                        monkeypatch)
    with pytest.raises(DomainError) as disabled:
        invoke(claimed)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    result = invoke(claimed)
    assert result['run_id'] == run['id'] and result['task_id'] == str(claimed['id'])
    assert result['grant_consumed'] and result['write_authorized'] is False
    assert result['external_result'] == 'UNKNOWN'
    with pytest.raises(DomainError) as replay:
        invoke(claimed)
    assert replay.value.code == 'RUN_GRANT_UNAVAILABLE'
    with connect() as conn:
        grant = conn.execute('''SELECT state,task_id,epoch,consumed_at FROM execution_grants
            WHERE run_id=%s''', (run['id'],)).fetchone()
        assert grant['state'] == 'CONSUMED' and grant['task_id'] == claimed['id']
        assert grant['epoch'] == claimed['epoch'] and grant['consumed_at']
        row = conn.execute('SELECT * FROM execution_write_intents WHERE run_id=%s',
                           (run['id'],)).fetchone()
        assert str(row['id']) == result['intent_id'] and row['worker_id'] == claimed['worker_id']
        assert row['run_fingerprint'] == run['fingerprint']
        plan = conn.execute('SELECT * FROM execution_publication_plans WHERE run_id=%s',
                            (run['id'],)).fetchone()
        assert plan['intent_id'] == row['id']
        assert plan['scope_digest'] == result['scope_digest']
        assert plan['snapshot_digest'] == result['publication_plan_digest']
        assert plan['snapshot']['scope'] == {
            'engine':'VERTICA','host':'vertica-lab','port':5433,
            'database':'AIServer','schema':'synthetic','table':'copied',
            'business_date':'2026-10-29','batch_code':'B01'}
        assert plan['snapshot']['staging_schema'] == 'etl_ai_p4_trial'
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                            (claimed['id'],)).fetchone()['status'] == 'RUNNING'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_write_intent_created'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_write_intent_created'").fetchone()['n'] == 1
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('UPDATE execution_write_intents SET epoch=epoch+1 WHERE run_id=%s',
                     (run['id'],))
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_write_intents WHERE run_id=%s',
                     (run['id'],))
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('UPDATE execution_publication_plans SET scope_digest=%s WHERE run_id=%s',
                     ('0'*64,run['id']))


def test_write_intent_fences_lease_pause_and_revocation(review_project, tmp_path,
                                                      admin, monkeypatch):
    _, operator, base, run, claimed = claimed_run(review_project, tmp_path,
                                                  admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    with pytest.raises(DomainError) as wrong:
        p4_write_intent.begin_write(claimed['id'], claimed['worker_id'],
                                    claimed['epoch'], 'wrong')
    assert wrong.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '21 seconds' WHERE id=%s",
                     (claimed['id'],))
    with pytest.raises(DomainError) as stale:
        invoke(claimed)
    assert stale.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute('UPDATE queue_tasks SET heartbeat_at=now() WHERE id=%s',
                     (claimed['id'],))
        conn.execute('UPDATE queue_control SET paused=true')
    with pytest.raises(DomainError) as paused:
        invoke(claimed)
    assert paused.value.code == 'EXECUTION_PAUSED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=false')
    revoked = operator.post(base + f'/jobs/{run["job_id"]}/runs/{run["id"]}/revoke',
                            json={'reason': '撤銷這次尚未開始寫入的授權。'})
    assert revoked.status_code == 200
    with pytest.raises(DomainError) as denied:
        invoke(claimed)
    assert denied.value.code == 'RUN_GRANT_UNAVAILABLE'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_write_intents').fetchone()['n'] == 0
        assert conn.execute('SELECT count(*) n FROM execution_publication_plans').fetchone()['n'] == 0


def test_write_intent_rolls_back_on_audit_failure(review_project, tmp_path,
                                                 admin, monkeypatch):
    _, _, _, run, claimed = claimed_run(review_project, tmp_path, admin,
                                        monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    monkeypatch.setattr(p4_write_intent, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        invoke(claimed)
    with connect() as conn:
        assert conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                            (run['id'],)).fetchone()['state'] == 'ISSUED'
        assert conn.execute('SELECT count(*) n FROM execution_write_intents').fetchone()['n'] == 0


def test_write_intent_rechecks_current_environment_grant(review_project,
                                                         tmp_path, admin, monkeypatch):
    owner, _, base, run, claimed = claimed_run(review_project, tmp_path,
                                               admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    assert owner.put(base + f'/environments/{run["environment_id"]}/grants/{run["requested_by"]}',
                     json={'actions': []}).status_code == 200
    with pytest.raises(DomainError) as withdrawn:
        invoke(claimed)
    assert withdrawn.value.code == 'ENVIRONMENT_ACCESS_DENIED'
    with connect() as conn:
        assert conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                            (run['id'],)).fetchone()['state'] == 'ISSUED'
        assert conn.execute('SELECT count(*) n FROM execution_write_intents').fetchone()['n'] == 0


def test_concurrent_write_intent_has_one_winner(review_project, tmp_path,
                                               admin, monkeypatch):
    _, _, _, run, claimed = claimed_run(review_project, tmp_path, admin,
                                        monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    def attempt(_):
        try:
            return invoke(claimed)
        except DomainError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, range(2)))
    assert len([item for item in outcomes if isinstance(item,dict)]) == 1
    assert 'RUN_GRANT_UNAVAILABLE' in outcomes
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_write_intents WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 1
