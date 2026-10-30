import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import active_sources, service
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from app.parse_worker import run_once
from psycopg.types.json import Jsonb
from test_auth import admin, auth_env, create_user
from test_reviews import approve, review_project, submit
from test_source_contracts import CONTRACT
from test_uploads import RAW, put, source, start

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')
BATCH={'business_date':'2026-10-29','batch_code':'B01'}


def ready_upload(c,base,s,tmp_path,raw=RAW):
    u=start(c,base,s,raw)
    route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=raw).status_code==200
    assert c.post(route+'/finalize',json={}).status_code==200
    assert run_once(uuid4(),tmp_path/'scratch')
    assert c.get(route).json()['status']=='VALID'
    confirmation=c.get(route+'/source-confirmation')
    assert confirmation.status_code==200,confirmation.text
    assert confirmation.json()['can_confirm']
    result=c.post(route+'/source-confirmation',json={'fingerprint':confirmation.json()['fingerprint'],'acknowledged':True})
    assert result.status_code==201,result.text
    return u


def choose(c,base,s,u,version=0,**headers):
    return c.post(base+f'/sources/{s["source_id"]}/active-upload',json={**BATCH,'upload_id':u['id']},
                  headers={'If-Match':f'"{version}"',**headers})


def test_source_owner_must_confirm_bound_snapshot(review_project,tmp_path):
    a,c,uid,base,job,_=review_project
    provider,_,provider_id=create_user(a,'source-owner',roles=['source_owner'])
    assert c.put(base+f'/members/{provider_id}',json={'roles':['source_owner']}).status_code==200
    source_response=c.post(base+f'/jobs/{job}/sources',json={**CONTRACT,'owner_user_id':provider_id,
        'fields':[{**field,'classification':'CONFIDENTIAL'} for field in CONTRACT['fields']]})
    assert source_response.status_code==201,source_response.text
    s=source_response.json()
    u=start(c,base,s)
    route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=RAW).status_code==200
    assert c.post(route+'/finalize',json={}).status_code==200
    assert run_once(uuid4(),tmp_path/'scratch')
    assert choose(c,base,s,u).json()['error']['code']=='SOURCE_OWNER_CONFIRMATION_REQUIRED'
    state=provider.get(route+'/source-confirmation')
    assert state.status_code==200 and state.json()['can_confirm']
    assert state.json()['snapshot']['data_owner_id']==provider_id
    assert state.json()['snapshot']['ai_sample_sharing']=='NONE'
    payload={'fingerprint':state.json()['fingerprint'],'acknowledged':True}
    assert c.post(route+'/source-confirmation',json=payload).status_code==403
    assert provider.post(route+'/source-confirmation',json={**payload,'acknowledged':False}).status_code==422
    assert provider.post(route+'/source-confirmation',json={**payload,'fingerprint':'0'*64}).status_code==409
    key={'Idempotency-Key':'source-owner-once'}
    saved=provider.post(route+'/source-confirmation',json=payload,headers=key)
    assert saved.status_code==201,saved.text
    assert provider.post(route+'/source-confirmation',json=payload,headers=key).json()==saved.json()
    assert provider.post(route+'/source-confirmation',json={**payload,'fingerprint':'1'*64},headers=key).status_code==409
    assert choose(c,base,s,u).status_code==201
    assert c.get(base+f'/jobs/{job}/source-readiness',params=BATCH).json()['status']=='READY_FOR_MANUAL_START'
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM source_confirmations')
    assert c.put(base+f'/members/{provider_id}',json={'roles':[]}).status_code==200
    assert provider.post(route+'/source-confirmation',json=payload,headers=key).status_code==403
    assert provider.get(route+'/source-confirmation').status_code==403
    changed=c.post(base+f'/sources/{s["source_id"]}/revisions',json={**CONTRACT,'owner_user_id':uid},
                   headers={'If-Match':'"1"'})
    assert changed.status_code==201,changed.text
    assert choose(c,base,s,u,1).json()['error']['code']=='SOURCE_CONTRACT_CHANGED'
    assert c.get(base+f'/jobs/{job}/source-readiness',params=BATCH).json()['status']=='BLOCKED_SOURCE_VALIDATION'


def test_readiness_explicit_selection_idempotency_and_history(review_project,tmp_path):
    _,c,_,base,job,_=review_project
    readiness=base+f'/jobs/{job}/source-readiness'
    assert c.get(readiness,params=BATCH).json()['status']=='BLOCKED_NO_SOURCE'
    s=source(c,base,job)
    u=ready_upload(c,base,s,tmp_path)
    assert c.get(readiness,params=BATCH).json()['status']=='BLOCKED_MISSING_SOURCE'
    endpoint=base+f'/sources/{s["source_id"]}/active-upload'
    assert c.get(endpoint,params=BATCH).headers['ETag']=='"0"'
    first=choose(c,base,s,u,**{'Idempotency-Key':'select-once'})
    assert first.status_code==201,first.text
    assert choose(c,base,s,u,**{'Idempotency-Key':'select-once'}).json()==first.json()
    ready=c.get(readiness,params=BATCH).json()
    assert ready['status']=='READY_FOR_MANUAL_START' and not ready['automatic_start']
    assert ready['dataset']['sources'][0]['rows']==1
    assert c.get(readiness,params=BATCH).json()['dataset_digest']==ready['dataset_digest']
    second=ready_upload(c,base,s,tmp_path,b'id,amount\n002,20.00\n')
    assert choose(c,base,s,second,**{'Idempotency-Key':'select-once'}).status_code==409
    assert c.get(endpoint,params=BATCH).json()['upload_id']==u['id']
    assert choose(c,base,s,second).json()['error']['code']=='SOURCE_SELECTION_CONFLICT'
    assert choose(c,base,s,second,1).status_code==200
    assert c.get(readiness,params=BATCH).json()['dataset_digest']!=ready['dataset_digest']
    history=c.get(base+f'/sources/{s["source_id"]}/selection-history',params=BATCH).json()
    assert [r['upload_id'] for r in history]==[second['id'],u['id']]
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM source_selection_history')
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM queue_tasks').fetchone()['n']==0
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='source_version_selected'").fetchone()['n']==2


def test_validation_batch_authorization_and_contract_gates(review_project,tmp_path):
    a,c,uid,base,job,_=review_project
    s=source(c,base,job)
    unready=start(c,base,s)
    assert choose(c,base,s,unready).json()['error']['code']=='SOURCE_NOT_VALIDATED'
    assert c.post(base+'/uploads/'+unready['id']+'/cancel',json={}).status_code==200
    u=ready_upload(c,base,s,tmp_path)
    endpoint=base+f'/sources/{s["source_id"]}/active-upload'
    assert c.post(endpoint,json={**BATCH,'upload_id':u['id']}).status_code==428
    for change in ({'business_date':'2026-10-30'},{'batch_code':'B02'}):
        assert c.post(endpoint,json={**BATCH,'upload_id':u['id'],**change},headers={'If-Match':'"0"'}).json()['error']['code']=='SOURCE_BATCH_MISMATCH'
    assert c.post(endpoint,json={**BATCH,'upload_id':'-'*36},headers={'If-Match':'"0"'}).status_code==422
    other=a.post('/api/projects',json={'name':'other','owner_id':uid}).json()['id']
    assert c.get(f'/api/projects/{other}/sources/{s["source_id"]}/active-upload',params=BATCH).status_code==404
    other_source=c.post(base+f'/jobs/{job}/sources',json={**CONTRACT,'name':'other source','required':False}).json()
    assert choose(c,base,other_source,u).json()['error']['code']=='SOURCE_BATCH_MISMATCH'
    provider,_,provider_id=create_user(a,'provider',roles=['source_owner'])
    assert c.put(base+f'/members/{provider_id}',json={'roles':['source_owner']}).status_code==200
    assert choose(provider,base,s,u).status_code==403
    assert choose(c,base,s,u).status_code==201
    assert c.post(base+f'/sources/{s["source_id"]}/revisions',json={**CONTRACT,'description':'changed'},headers={'If-Match':'"1"'}).status_code==201
    assert c.get(base+f'/jobs/{job}/source-readiness',params=BATCH).json()['status']=='BLOCKED_SOURCE_VALIDATION'
    assert choose(c,base,s,u,1).json()['error']['code']=='SOURCE_CONTRACT_CHANGED'
    assert c.put(base+f'/members/{provider_id}',json={'roles':[]}).status_code==200
    assert provider.get(endpoint,params=BATCH).status_code==403


def test_concurrent_selection_only_one_wins(review_project,tmp_path):
    _,c,uid,base,job,_=review_project
    s=source(c,base,job)
    candidates=[ready_upload(c,base,s,tmp_path) for _ in range(2)]
    actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1]); sid=UUID(s['source_id'])
    def select(u):
        data={**BATCH,'upload_id':u['id']}
        try:
            return service.command(actor,project,str(uuid4()),data,
                lambda conn:active_sources.select(conn,actor,project,sid,data,'"0"'))[1]
        except DomainError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(select,candidates))==[201,409]


def test_dataset_selection_preserves_requirement_approval(review_project,tmp_path):
    _,c,_,base,job,payload=review_project
    s=source(c,base,job)
    u=ready_upload(c,base,s,tmp_path)
    review=submit(c,base,job,payload)
    approved=approve(c,base,review)
    assert approved.status_code==200
    assert choose(c,base,s,u).status_code==201
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approval_invalidations WHERE approval_id=%s',(approved.json()['id'],)).fetchone()
        assert conn.execute('SELECT status FROM review_items WHERE id=%s',(review['id'],)).fetchone()['status']=='APPROVED'


def test_required_optional_empty_and_atomic_selection(review_project,tmp_path,monkeypatch):
    _,c,uid,base,job,_=review_project
    required=source(c,base,job)
    optional=c.post(base+f'/jobs/{job}/sources',json={**CONTRACT,'name':'optional','required':False}).json()
    assert optional['source_id']
    empty=ready_upload(c,base,required,tmp_path,b'id,amount\n')
    actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1]); sid=UUID(required['source_id'])
    def fail(*args,**kwargs):
        raise RuntimeError('injected audit failure')
    with monkeypatch.context() as patch:
        patch.setattr(active_sources,'emit',fail)
        with pytest.raises(RuntimeError):
            service.command(actor,project,'atomic-selection',{},lambda conn:active_sources.select(
                conn,actor,project,sid,{**BATCH,'upload_id':empty['id']},'"0"'))
    assert c.get(base+f'/sources/{sid}/active-upload',params=BATCH).json() is None
    assert choose(c,base,required,empty).status_code==201
    ready=c.get(base+f'/jobs/{job}/source-readiness',params=BATCH).json()
    assert ready['status']=='READY_FOR_MANUAL_START'
    assert ready['dataset']['sources'][0]['rows']==0
    source(c,base,job)
    assert c.get(base+f'/jobs/{job}/source-readiness',params=BATCH).json()['status']=='BLOCKED_MISSING_SOURCE'


def test_dataset_invalidation_starts_at_s4_and_matches_batch(review_project,tmp_path):
    # Synthetic downstream rows test invalidation boundaries only; real S4
    # reviews require server-verified candidate, oracle and connection proof.
    _,c,_,base,job,payload=review_project
    s=source(c,base,job); u=ready_upload(c,base,s,tmp_path)
    review=submit(c,base,job,payload)
    assert approve(c,base,review).status_code==200
    approvals=[]
    with connect() as conn:
        for stage,batch in [(3,'B01'),(4,'B01'),(4,'OTHER')]:
            rid=uuid4(); aid=uuid4()
            conn.execute('''INSERT INTO review_items(id,project_id,job_id,revision_id,environment_id,mode,stage,
                snapshot,fingerprint,submitted_by,assigned_to,status)
                SELECT %s,project_id,job_id,revision_id,environment_id,mode,%s,%s,fingerprint,submitted_by,assigned_to,'APPROVED'
                FROM review_items WHERE id=%s''',(rid,stage,Jsonb({'dataset':{**BATCH,'batch_code':batch}}),review['id']))
            conn.execute('''INSERT INTO approvals(id,project_id,review_id,reviewer_id,reviewer_person_id,fingerprint,mode)
                SELECT %s,project_id,%s,reviewer_id,reviewer_person_id,fingerprint,mode FROM approvals WHERE review_id=%s''',(aid,rid,review['id']))
            approvals.append(aid)
    assert choose(c,base,s,u).status_code==201
    with connect() as conn:
        rows=conn.execute('SELECT * FROM approval_invalidations').fetchall()
        assert len(rows)==1 and rows[0]['approval_id']==approvals[1]
        assert rows[0]['reason']=='DATASET_CHANGED' and rows[0]['semantic_restart_stage']==4
    assert c.post(base+f'/jobs/{job}/reviews',json={**payload,'stage':4}).json()['error']['code']=='EXECUTION_EVIDENCE_SERVER_ONLY'
