import os
from uuid import UUID, uuid4

import pytest
from app import execution_runs, queue
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_p4_queue_binding import ready
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')
REASON = '操作員人工取消本次試用執行授權。'


def test_run_list_scope_revoke_once_and_audit(review_project, tmp_path, admin,
                                              monkeypatch):
    platform, owner, operator, _, base, run, _ = ready(review_project,
                                                       tmp_path, admin, monkeypatch)
    route = base + f'/jobs/{run["job_id"]}/runs'
    listed = operator.get(route, params={'environment_id': run['environment_id']})
    assert listed.status_code == 200 and [item['id'] for item in listed.json()] == [run['id']]
    assert operator.get(route, params={'environment_id': str(uuid4())}).status_code == 403
    assert platform.get(route, params={'environment_id': run['environment_id']}).status_code == 403
    assert owner.get(route, params={'environment_id': run['environment_id']}).status_code == 403
    other, _, other_id = create_user(platform, 'other-run-operator',
                                    roles=['operator', 'data_reader'])
    assert owner.put(base + f'/members/{other_id}', json={
        'roles': ['operator', 'data_reader']}).status_code == 200
    assert owner.put(base + f'/environments/{run["environment_id"]}/grants/{other_id}',
                     json={'actions': ['execute']}).status_code == 200
    assert other.get(route + '/' + run['id']).status_code == 200
    assert other.post(route + '/' + run['id'] + '/revoke',
                      json={'reason': REASON}).json()['error']['code'] == 'RUN_REQUESTER_REQUIRED'
    path = route + '/' + run['id'] + '/revoke'
    key = str(uuid4())
    revoked = operator.post(path, json={'reason': REASON},
                            headers={'Idempotency-Key': key})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()['grant_state'] == 'REVOKED'
    assert operator.post(path, json={'reason': REASON},
                         headers={'Idempotency-Key': key}).json() == revoked.json()
    assert operator.post(path, json={'reason': REASON + ' 修改'},
                         headers={'Idempotency-Key': key}).json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    assert operator.post(path, json={'reason': REASON}).json()['error']['code'] == 'RUN_GRANT_UNAVAILABLE'
    assert operator.get(route + '/' + run['id']).json()['grant_state'] == 'REVOKED'
    with pytest.raises(DomainError) as unavailable, connect() as conn:
        execution_runs.eligible(conn, UUID(base.split('/')[-1]), UUID(run['id']))
    assert unavailable.value.code == 'RUN_GRANT_UNAVAILABLE'
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='run_grant_revoked'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='run_grant_revoked'").fetchone()['n'] == 1


def test_revoke_queued_run_cancels_without_replay(review_project, tmp_path, admin,
                                                 monkeypatch):
    _, _, operator, _, base, run, body = ready(review_project,
                                               tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    queued = operator.post(base + '/queue', json=body).json()
    route = base + f'/jobs/{run["job_id"]}/runs'
    revoked = operator.post(route + '/' + run['id'] + '/revoke',
                            json={'reason': REASON})
    assert revoked.status_code == 200 and revoked.json()['task_status'] == 'CANCELLED'
    assert revoked.json()['reconciliation_required'] is False
    assert operator.get(route + '/' + run['id']).json()['task_id'] == queued['id']
    assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
    with connect() as conn:
        task = conn.execute('SELECT status,reconciliation FROM queue_tasks WHERE id=%s',
                            (queued['id'],)).fetchone()
        assert task == {'status': 'CANCELLED', 'reconciliation': 'RUN_GRANT_REVOKED'}
        assert conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                            (run['id'],)).fetchone()['state'] == 'REVOKED'


def test_revoke_running_retains_slot_for_reconciliation(review_project, tmp_path,
                                                       admin, monkeypatch):
    _, _, operator, _, base, run, body = ready(review_project,
                                               tmp_path, admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_QUEUE_BINDING', 'enabled')
    queued = operator.post(base + '/queue', json=body).json()
    claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
    revoked = operator.post(base + f'/jobs/{run["job_id"]}/runs/{run["id"]}/revoke',
                            json={'reason': REASON})
    assert revoked.status_code == 200 and revoked.json()['task_status'] == 'RUNNING'
    assert revoked.json()['reconciliation_required'] is True
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",
                     (queued['id'],))
    assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
    detail = operator.get(base + f'/jobs/{run["job_id"]}/runs/{run["id"]}').json()
    assert detail['task_status'] == 'UNKNOWN' and detail['reconciliation_required'] is True
    with pytest.raises(DomainError) as fenced:
        queue.worker_update(claimed['id'], claimed['worker_id'], claimed['epoch'],
                            claimed['lease_token'])
    assert fenced.value.code == 'WORKER_FENCED'
