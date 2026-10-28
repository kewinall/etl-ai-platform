import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from app import todos
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_reviews import review_project, submit

__all__ = ['admin','auth_env','review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def test_due_authorization_audit_and_overdue_once(review_project):
    a,c,_,base,job,p = review_project
    submit(c,base,job,p)
    item = c.get(base+'/todos').json()[0]
    viewer,_,vid = create_user(a,'observer')
    assert c.put(base+f'/members/{vid}',json={'roles':['viewer']}).status_code==200
    due = (datetime.now(UTC)-timedelta(hours=1)).isoformat()
    payload = {'due_at':due,'reason':'合成逾期驗證'}
    route = base+f'/todos/{item["id"]}/due'
    assert viewer.put(route,json=payload,headers={'If-Match':'"1"'}).status_code==403
    assert c.put(route,json=payload).status_code==428
    assert c.put(route,json={**payload,'reason':' '},headers={'If-Match':'"1"'}).status_code==422
    assert c.put(route,json=payload,headers={'If-Match':'"1"'}).status_code==200
    assert c.put(route,json=payload,headers={'If-Match':'"1"'}).status_code==409
    with ThreadPoolExecutor(max_workers=5) as pool:
        assert sum(pool.map(lambda _:todos.remind_once(),range(5)))==1
    assert c.put(route,json=payload,headers={'If-Match':'"2"'}).status_code==200
    assert todos.remind_once() is False
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='todo_overdue'").fetchone()['n']==1
        audit = conn.execute("SELECT payload FROM audit_events WHERE kind='todo_due_changed' ORDER BY created_at LIMIT 1").fetchone()['payload']
        assert audit['before'] is None and audit['after'] and audit['reason']=='合成逾期驗證'


def test_return_resubmit_new_reminder_and_atomic_failure(review_project,monkeypatch):
    _,c,uid,base,job,p = review_project
    due = (datetime.now(UTC)-timedelta(hours=1)).isoformat()
    item = submit(c,base,job,{**p,'due_at':due})
    original = todos.emit
    def fail(*args,**kwargs):
        raise RuntimeError('synthetic outbox failure')
    monkeypatch.setattr(todos,'emit',fail)
    with pytest.raises(RuntimeError):
        todos.remind_once()
    with connect() as conn:
        assert conn.execute('SELECT reminded_at FROM work_items').fetchone()['reminded_at'] is None
    monkeypatch.setattr(todos,'emit',original)
    assert todos.remind_once()
    returned = c.post(base+f'/reviews/{item["id"]}/return',json={'fingerprint':item['fingerprint'],'reason':'補充需求','items':['說明資料用途'],'assignee_id':uid,'due_at':due},headers={'If-Match':'"1"'})
    assert returned.status_code==200
    assert todos.remind_once() is False
    new = submit(c,base,job,{**p,'due_at':due})
    assert new['id']!=item['id']
    assert todos.remind_once()
    rows = c.get(base+'/todos').json()
    assert len(rows)==2 and sum(bool(r['closed_at']) for r in rows)==1


def test_context_and_artifact_lists_recheck_project_access(review_project):
    a,c,_,base,_,p = review_project
    assert a.get(base+'/context').status_code==403
    assert a.get(base+'/member-candidates').status_code==403
    assert a.get(base+'/artifacts',params={'revision_id':p['revision_id']}).status_code==403
    assert c.get(base+'/context').status_code==200
    assert c.get(base+'/member-candidates').status_code==200
    artifacts = c.get(base+'/artifacts',params={'revision_id':p['revision_id']}).json()
    assert [r['id'] for r in artifacts]==[p['evidence'][0]['artifact_id']]
