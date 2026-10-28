import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import psycopg
import pytest
from app import events, service
from app.access import Actor
from app.db import connect
from app.identity import token_digest
from test_auth import admin, auth_env, create_user, sign_in

__all__ = ["admin", "auth_env"]

pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'), reason='PostgreSQL required')


def project(a, uid):
    return a.post('/api/projects',json={'name':'Events','owner_id':uid}).json()['id']


def job(a, p):
    r = a.post(f'/api/projects/{p}/jobs',json={'name':'Job'})
    assert r.status_code == 201,r.text
    return r.json()['id']


def save(a,p,j,spec,version,key=None):
    headers = {'If-Match':f'"{version}"'}
    if key:
        headers['Idempotency-Key'] = key
    return a.post(f'/api/projects/{p}/jobs/{j}/revisions',json={'spec':spec},headers=headers)


def drain():
    for _ in range(100):
        if not events.dispatch_once():
            return
    raise AssertionError('outbox did not drain')


def test_two_users_conflict_draft_survives_relogin(admin):
    a, _, uid = admin
    b, password, bid = create_user(a,roles=['editor'])
    p = project(a,uid)
    assert a.put(f'/api/projects/{p}/members/{bid}',json={'roles':['editor']}).status_code == 200
    j = job(a,p)
    assert b.get(f'/api/projects/{p}/jobs/{j}').headers['etag'] == '"0"'
    assert save(a,p,j,{'value':'winner'},0).status_code == 201
    conflict = save(b,p,j,{'value':'retained'},0,'conflict')
    assert conflict.status_code == 409
    draft_id = conflict.json()['error']['details']['draft_id']
    assert b.post('/api/auth/logout',json={}).status_code == 200
    assert sign_in(b,'editor',password).status_code == 200
    url = f'/api/projects/{p}/drafts/{draft_id}'
    assert b.get(url).json()['spec'] == {'value':'retained'}
    again = save(b,p,j,{'value':'retained'},0,'conflict')
    assert again.status_code == 409
    assert again.json()['error']['details']['draft_id'] == draft_id
    assert a.get(url).status_code == 404
    assert a.get(f'/api/projects/{p}/jobs/{j}').json()['version'] == 1
    with connect() as db:
        assert db.execute('SELECT count(*) n FROM drafts WHERE id=%s',(draft_id,)).fetchone()['n'] == 1
        assert db.execute("SELECT count(*) n FROM audit_events WHERE kind='draft_saved'").fetchone()['n'] == 1
    assert a.put(f'/api/projects/{p}/members/{bid}',json={'roles':[]}).status_code == 200
    assert b.get(url).status_code == 403


def test_diff_typed_paths_and_private_manual_draft(admin):
    a, _, uid = admin
    p = project(a,uid)
    j = job(a,p)
    first = save(a,p,j,{'a/b':{'~x':True},'deleted':1,'arr':[1,2]},0).json()
    second = save(a,p,j,{'a/b':{'~x':1},'added':'ok','arr':[2]},1).json()
    r = a.get(f'/api/projects/{p}/jobs/{j}/diff',params={'before':first['id'],'after':second['id']})
    assert r.status_code == 200
    changes = {c['path']:c for c in r.json()['changes']}
    assert changes['/a~1b/~0x']['operation'] == 'replace'
    assert changes['/deleted']['operation'] == 'remove'
    assert changes['/added']['operation'] == 'add'
    assert changes['/arr']['after'] == [2]
    other = job(a,p)
    assert a.get(f'/api/projects/{p}/jobs/{other}/diff',params={'before':first['id'],'after':second['id']}).status_code == 404
    body = {'base_version':'"2"','spec':{'draft':'manual'}}
    url = f'/api/projects/{p}/jobs/{j}/drafts'
    one = a.post(url,json=body,headers={'Idempotency-Key':'manual'})
    two = a.post(url,json=body,headers={'Idempotency-Key':'manual'})
    assert one.status_code == two.status_code == 201
    assert one.json()['id'] == two.json()['id']
    assert a.get(url).json()[0]['spec'] == body['spec']


def test_audit_outbox_and_business_write_are_atomic(admin,monkeypatch):
    a, _, uid = admin
    p = project(a,uid)
    actor = Actor(UUID(uid),1,token_digest(a.cookies['etl_session']))
    with connect() as db:
        before = [db.execute(f'SELECT count(*) n FROM {table}').fetchone()['n'] for table in ['jobs','audit_events','outbox']]
    emit = service.emit
    def fail_after_insert(*args,**kwargs):
        emit(*args,**kwargs)
        raise RuntimeError('injected transaction failure')
    monkeypatch.setattr(service,'emit',fail_after_insert)
    with pytest.raises(RuntimeError):
        service.command(actor,p,'atomic',{'operation':'create_job','name':'rollback'},
                        lambda c: service.create_job(c,actor,p,'rollback'))
    with connect() as db:
        after = [db.execute(f'SELECT count(*) n FROM {table}').fetchone()['n'] for table in ['jobs','audit_events','outbox']]
        assert after == before
        assert not db.execute("SELECT 1 FROM idempotency_results WHERE key='atomic'").fetchone()
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("UPDATE audit_events SET kind='tampered'")


def test_failed_delivery_preserves_revision_and_retry_is_unique(admin,monkeypatch):
    a, _, uid = admin
    p = project(a,uid)
    j = job(a,p)
    drain()
    rev = save(a,p,j,{'value':'committed'},0).json()['id']
    original = events.insert_notification
    def fail_after_insert(*args):
        original(*args)
        raise RuntimeError('injected delivery failure')
    monkeypatch.setattr(events,'insert_notification',fail_after_insert)
    with pytest.raises(RuntimeError):
        events.dispatch_once()
    with connect() as db:
        row = db.execute('SELECT o.* FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.subject_id=%s',(rev,)).fetchone()
        assert row['status'] == 'pending' and row['attempts'] == 1
        event_id = row['event_id']
        assert db.execute('SELECT 1 FROM revisions WHERE id=%s',(rev,)).fetchone()
        assert db.execute('SELECT count(*) n FROM notifications WHERE event_id=%s',(event_id,)).fetchone()['n'] == 0
        db.execute('UPDATE outbox SET available_at=now() WHERE event_id=%s',(event_id,))
    monkeypatch.setattr(events,'insert_notification',original)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: events.dispatch_once(), range(2))) == [False,True]
    with connect() as db:
        db.execute("UPDATE outbox SET status='pending' WHERE event_id=%s",(event_id,))
    assert events.dispatch_once()  # simulated duplicate delivery after lost acknowledgement
    with connect() as db:
        rows = db.execute('SELECT * FROM notifications WHERE event_id=%s',(event_id,)).fetchall()
        assert len(rows) == 1
        nid = rows[0]['id']
    url = f'/api/projects/{p}/notifications/{nid}/read'
    for _ in range(2):
        assert a.post(url,json={},headers={'Idempotency-Key':'read-once'}).status_code == 200
    listed = a.get(f'/api/projects/{p}/notifications').json()
    assert next(n for n in listed if n['id']==str(nid))['read_at'] is not None
    assert a.get(f'/api/projects/{p}/audit').status_code == 200


def test_revoke_before_delivery_and_notification_ownership(admin):
    a, _, uid = admin
    b, _, bid = create_user(a,roles=['editor'])
    p = project(a,uid)
    assert a.put(f'/api/projects/{p}/members/{bid}',json={'roles':['editor']}).status_code == 200
    drain()
    j = job(b,p)
    assert a.put(f'/api/projects/{p}/members/{bid}',json={'roles':[]}).status_code == 200
    drain()
    with connect() as db:
        event = db.execute("SELECT id FROM audit_events WHERE kind='job_created' AND subject_id=%s",(j,)).fetchone()['id']
        assert db.execute('SELECT count(*) n FROM notifications WHERE event_id=%s',(event,)).fetchone()['n'] == 0
    assert b.get(f'/api/projects/{p}/notifications').status_code == 403
    assert a.put(f'/api/projects/{p}/members/{bid}',json={'roles':['editor']}).status_code == 200
    own = a.get(f'/api/projects/{p}/notifications').json()[0]['id']
    assert b.post(f'/api/projects/{p}/notifications/{own}/read',json={}).status_code == 404
