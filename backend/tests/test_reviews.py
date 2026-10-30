import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import reviews
from app.access import Actor
from app.db import connect
from app.service import artifact_path
from test_auth import admin, auth_env, create_user

__all__ = ['admin','auth_env']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')
SPEC = {'requirements':'合成客戶依地區計數','sources':[{'name':'customers','fields':['region','customer_id']}],'target':'synthetic_counts'}


@pytest.fixture
def review_project(admin):
    a,_,_ = admin
    c,_,uid = create_user(a,roles=['project_admin','editor','reviewer','data_reader','source_owner'])
    p = a.post('/api/projects',json={'name':'Review','owner_id':uid}).json()['id']
    base = f'/api/projects/{p}'
    assert c.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','reviewer','data_reader','source_owner']}).status_code == 200
    env = c.post(base+'/environments',json={'name':'Trial','mode':'TRIAL'}).json()['id']
    assert c.put(base+f'/environments/{env}/grants/{uid}',json={'actions':['review']}).status_code == 200
    job = c.post(base+'/jobs',json={'name':'Requirement'}).json()['id']
    rev = c.post(base+f'/jobs/{job}/revisions',json={'spec':SPEC},headers={'If-Match':'"0"'}).json()['id']
    artifact = c.post(base+'/artifacts',json={'revision_id':rev,'filename':'requirements.txt','content':'人工需求核對：合成來源 region/customer_id，目標依地區計數。'}).json()['id']
    payload = {'revision_id':rev,'environment_id':env,'stage':2,'reviewer_id':uid,'evidence':[{'artifact_id':artifact,'kind':'requirements'}]}
    return a,c,uid,base,job,payload


def submit(c,base,job,payload):
    r = c.post(base+f'/jobs/{job}/reviews',json=payload)
    assert r.status_code == 201,r.text
    return r.json()


def approve(c,base,item,**kwargs):
    return c.post(base+f'/reviews/{item["id"]}/approve',json={'fingerprint':item['fingerprint']},headers={'If-Match':f'"{item["version"]}"',**kwargs})


def test_trial_approval_atomic_snapshot_and_idempotency(review_project):
    a,c,_,base,job,p = review_project
    item = submit(c,base,job,p)
    from app.contracts import digest
    with connect() as conn:
        stored=conn.execute("SELECT digest FROM control_commands WHERE response->>'id'=%s",(item['id'],)).fetchone()
        legacy={'operation':'submit_review','project_id':base.split('/')[-1],'job_id':job,**p,'due_at':None}
        assert stored['digest']==digest(legacy)
    assert a.get(base+'/reviews').status_code == 403
    key = str(uuid4())
    r = approve(c,base,item,**{'Idempotency-Key':key})
    assert r.status_code == 200,r.text
    assert r.json()['mode']=='TRIAL'
    assert approve(c,base,item,**{'Idempotency-Key':key}).json()==r.json()
    assert approve(c,base,item).status_code==409
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM approvals').fetchone()['n']==1
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='review_approved'").fetchone()['n']==1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='review_approved'").fetchone()['n']==1
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute("UPDATE approvals SET mode='PRODUCTION'")
    stages = c.get(base+f'/jobs/{job}/stages').json()['stages']
    assert [s['stage'] for s in stages]==[f'S{i}' for i in range(1,8)]
    assert stages[2]['blocking_reason']=='ENVIRONMENT_REQUIRED'
    assert stages[3]['blocking_reason']=='EXECUTION_CONTEXT_REQUIRED'
    assert all(s['blocking_reason']=='CAPABILITY_NOT_READY' for s in stages[4:])


def test_missing_tampered_cross_revision_and_future_evidence(review_project):
    _,c,_,base,job,p = review_project
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'evidence':[]}).status_code==409
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'stage':5}).json()['error']['code']=='CAPABILITY_NOT_READY'
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'evidence':[{'artifact_id':str(uuid4()),'kind':'requirements'}]}).status_code==404
    item = submit(c,base,job,p)
    path = artifact_path(UUID(base.split('/')[-1]),UUID(p['evidence'][0]['artifact_id']))
    path.write_text('tampered')
    r = approve(c,base,item)
    assert r.status_code==409 and r.json()['error']['code']=='EVIDENCE_DIGEST_MISMATCH'
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approvals').fetchone()


def test_new_revision_preserves_history_and_rejects_old_page(review_project):
    _,c,_,base,job,p = review_project
    item = submit(c,base,job,p)
    assert approve(c,base,item).status_code==200
    new = c.post(base+f'/jobs/{job}/revisions',json={'spec':{**SPEC,'mapping':{'region':'area'}}},headers={'If-Match':'"1"'})
    assert new.status_code==201,new.text
    assert approve(c,base,item).status_code==409
    with connect() as conn:
        row = conn.execute('SELECT * FROM approval_invalidations').fetchone()
        assert str(row['new_revision_id'])==new.json()['id']
        assert row['semantic_restart_stage']==3
        assert conn.execute('SELECT count(*) n FROM approvals').fetchone()['n']==1
    assert c.post(base+f'/jobs/{job}/reviews',json=p).status_code==409
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'revision_id':new.json()['id']}).status_code==404


def test_return_requires_owner_items_and_resubmit_new_item(review_project):
    _,c,uid,base,job,p = review_project
    item = submit(c,base,job,p)
    route = base+f'/reviews/{item["id"]}/return'
    payload = {'fingerprint':item['fingerprint'],'reason':'補齊目標語意','items':['說明 NULL 與空字串'],'assignee_id':uid}
    assert c.post(route,json={**payload,'items':[]},headers={'If-Match':'"1"'}).status_code==422
    assert c.post(route,json={**payload,'reason':' '},headers={'If-Match':'"1"'}).status_code==422
    r = c.post(route,json=payload,headers={'If-Match':'"1"'})
    assert r.status_code==200,r.text
    again = submit(c,base,job,p)
    assert again['id']!=item['id']
    assert approve(c,base,item).status_code==409
    assert approve(c,base,again).status_code==200


def test_production_same_person_other_account_denied_distinct_allowed(review_project):
    a,c,uid,base,job,p = review_project
    prod = c.post(base+'/environments',json={'name':'Formal','mode':'PRODUCTION'}).json()['id']
    assert c.put(base+f'/environments/{prod}/grants/{uid}',json={'actions':['review']}).status_code==200
    with connect() as conn:
        person = str(conn.execute('SELECT person_id FROM users WHERE id=%s',(uid,)).fetchone()['person_id'])
    for username,person_id,expected in [('same',person,403),('different',None,200)]:
        reviewer,_,rid = create_user(a,username,roles=['reviewer'],person_id=person_id)
        assert c.put(base+f'/members/{rid}',json={'roles':['reviewer']}).status_code==200
        assert c.put(base+f'/environments/{prod}/grants/{rid}',json={'actions':['review']}).status_code==200
        item = submit(c,base,job,{**p,'environment_id':prod,'reviewer_id':rid})
        r = approve(reviewer,base,item)
        assert r.status_code==expected,r.text
        if expected==403:
            assert r.json()['error']['code']=='DISTINCT_PERSON_REQUIRED'
            returned = reviewer.post(base+f'/reviews/{item["id"]}/return',json={'fingerprint':item['fingerprint'],'reason':'改由不同自然人覆核','items':['重新指定審核人'],'assignee_id':uid},headers={'If-Match':'"1"'})
            assert returned.status_code==200,returned.text


def test_revoked_review_and_event_failure_rollback(review_project,monkeypatch):
    _,c,uid,base,job,p = review_project
    item = submit(c,base,job,p)
    def fail(*args,**kwargs):
        raise RuntimeError('injected outbox failure')
    with monkeypatch.context() as patch:
        patch.setattr(reviews,'emit',fail)
        with pytest.raises(RuntimeError), connect() as conn:
            reviews.approve(conn,Actor(UUID(uid)),UUID(base.split('/')[-1]),UUID(item['id']),'"1"',item['fingerprint'])
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approvals').fetchone()
        assert conn.execute('SELECT status FROM review_items').fetchone()['status']=='PENDING'
    assert c.put(base+f'/environments/{p["environment_id"]}/grants/{uid}',json={'actions':[]}).status_code==200
    assert approve(c,base,item).status_code==403


def test_reassign_invalidates_old_page_and_cannot_rewrite_approval(review_project):
    a,c,_,base,job,p = review_project
    other,_,oid = create_user(a,'other',roles=['reviewer'])
    assert c.put(base+f'/members/{oid}',json={'roles':['reviewer']}).status_code==200
    assert c.put(base+f'/environments/{p["environment_id"]}/grants/{oid}',json={'actions':['review']}).status_code==200
    item = submit(c,base,job,p)
    data = {'reviewer_id':oid,'reason':'輪值改派'}
    r = c.post(base+f'/reviews/{item["id"]}/reassign',json=data,headers={'If-Match':'"1"'})
    assert r.status_code==200,r.text
    assert r.json()['fingerprint']==item['fingerprint'] and r.json()['version']==2
    assert approve(c,base,item).status_code==409
    assert approve(other,base,r.json()).status_code==200
    assert c.post(base+f'/reviews/{item["id"]}/reassign',json=data,headers={'If-Match':'"3"'}).status_code==409


def test_save_and_approve_race_never_leaves_current_approval(review_project):
    _,c,uid,base,job,p = review_project
    item = submit(c,base,job,p)
    from app import service
    from app.contracts import DomainError
    pid = UUID(base.split('/')[-1])
    actor = Actor(UUID(uid))
    def decide():
        try:
            with connect() as conn:
                reviews.approve(conn,actor,pid,UUID(item['id']),'"1"',item['fingerprint'])
            return 'approved'
        except DomainError as error:
            return error.code
    def save():
        return service.command(actor,pid,str(uuid4()),{'race':'save'},lambda conn:service.save_revision(conn,actor,pid,UUID(job),'"1"',{**SPEC,'requirements':'新需求'}))
    with ThreadPoolExecutor(max_workers=2) as pool:
        approval = pool.submit(decide)
        saved = pool.submit(save)
        assert saved.result()[1]==201
        assert approval.result() in {'approved','STALE_REVIEW'}
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approvals a LEFT JOIN approval_invalidations i ON a.id=i.approval_id WHERE i.approval_id IS NULL').fetchone()


def test_environment_snapshot_and_missing_version_block_approval(review_project):
    _,c,_,base,job,p = review_project
    item = submit(c,base,job,p)
    route = base+f'/reviews/{item["id"]}/approve'
    assert c.post(route,json={'fingerprint':item['fingerprint']}).status_code==428
    assert c.post(route,json={'fingerprint':'0'*64},headers={'If-Match':'"1"'}).status_code==409
    with connect() as conn:
        conn.execute("UPDATE environments SET name='Changed' WHERE id=%s",(p['environment_id'],))
    r = approve(c,base,item)
    assert r.status_code==409 and r.json()['error']['code']=='SNAPSHOT_CHANGED'
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approvals').fetchone()


def test_incomplete_requirement_spec_cannot_enter_review(review_project):
    _,c,_,base,job,p = review_project
    rev = c.post(base+f'/jobs/{job}/revisions',json={'spec':{'requirements':' ','sources':[{}],'target':True}},headers={'If-Match':'"1"'}).json()['id']
    r = c.post(base+f'/jobs/{job}/reviews',json={**p,'revision_id':rev})
    assert r.status_code==409 and r.json()['error']['code']=='SPEC_INCOMPLETE'
