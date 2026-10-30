import os

import psycopg
import pytest
from app import design_reviews
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_design_contract import field
from test_design_versions import payload, save
from test_reviews import approve, review_project, submit

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def design(c,base,job,p,creator=None):
    data=payload(c,base,job,p['revision_id'])
    result=save(creator or c,base,job,data); assert result.status_code==201,result.text
    saved=result.json()
    assert confirm_intent(creator or c,base,job,saved).status_code==201
    return saved,data


def confirm_intent(c,base,job,design,metrics=None,version=None):
    return c.post(base+f'/jobs/{job}/design/revisions/{design["id"]}/intent',
        json={'design_digest':design['design_digest'],'confirmed':True,'metrics':metrics or []},
        headers={'If-Match':f'"{version or design["number"]}"'})


def request(p,d):
    return {**p,'stage':3,'evidence':[],'design_revision_id':d['id']}


def state(c,base,job,p):
    return c.get(base+f'/jobs/{job}/design-review-context',params={'environment_id':p['environment_id']}).json()


def test_s3_requires_current_s2_and_server_generated_design(review_project):
    _,c,_,base,job,p=review_project
    data=payload(c,base,job,p['revision_id']); d=save(c,base,job,data).json()
    assert state(c,base,job,p)['blocking_reason']=='REQUIREMENTS_APPROVAL_REQUIRED'
    upstream=submit(c,base,job,p); accepted=approve(c,base,upstream); assert accepted.status_code==200
    assert state(c,base,job,p)['blocking_reason']=='DESIGN_INTENT_REQUIRED'
    assert c.post(base+f'/jobs/{job}/reviews',json=request(p,d)).json()['error']['code']=='DESIGN_INTENT_REQUIRED'
    assert confirm_intent(c,base,job,d).status_code==201
    ctx=state(c,base,job,p); assert ctx['ready'] and not ctx['snapshot']['execution_ready']
    assert ctx['snapshot']['upstream_approval_id']==accepted.json()['id']
    assert ctx['snapshot']['design_digest']==d['design_digest']
    assert ctx['snapshot']['intent_digest']
    assert c.post(base+f'/jobs/{job}/reviews',json={**request(p,d),'evidence':p['evidence']}).json()['error']['code']=='DESIGN_EVIDENCE_SERVER_ONLY'
    item=submit(c,base,job,request(p,d))
    assert approve(c,base,item).status_code==200
    assert approve(c,base,item).status_code==409
    from test_testsets import plan
    from test_testsets import save as save_testset
    assert save_testset(c,base+f'/jobs/{job}/testset',{'design_revision_id':d['id'],
        'plan':plan(d['design']['sources'][0]['source_id'])}).status_code==201
    assert state(c,base,job,p)['fingerprint']==ctx['fingerprint']
    with connect() as conn:
        assert conn.execute('SELECT status FROM review_items WHERE id=%s',(item['id'],)).fetchone()['status']=='APPROVED'
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'stage':4}).json()['error']['code']=='EXECUTION_EVIDENCE_SERVER_ONLY'
    stages=c.get(base+f'/jobs/{job}/stages',params={'environment_id':p['environment_id']}).json()['stages']
    assert stages[2]['ready'] and not stages[3]['ready']
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM oracle_confirmations').fetchone()['n']==0


def test_return_resubmit_and_changed_design_reject_old_approval(review_project):
    _,c,uid,base,job,p=review_project
    d,data=design(c,base,job,p); assert approve(c,base,submit(c,base,job,p)).status_code==200
    item=submit(c,base,job,request(p,d))
    returned=c.post(base+f'/reviews/{item["id"]}/return',json={'fingerprint':item['fingerprint'],
        'reason':'補齊欄位命名說明','items':['核對輸出名稱'],'assignee_id':uid},headers={'If-Match':'"1"'})
    assert returned.status_code==200,returned.text
    next_item=submit(c,base,job,request(p,d)); assert next_item['id']!=item['id']
    assert save(c,base,job,data,1).status_code==201
    assert approve(c,base,next_item).json()['error']['code']=='STALE_REVIEW'
    assert c.post(base+f'/jobs/{job}/reviews',json=request(p,d)).json()['error']['code']=='DESIGN_CONTEXT_CHANGED'


def test_engine_change_rejects_old_page_and_allows_new_review(review_project,monkeypatch):
    _,c,_,base,job,p=review_project
    d,_=design(c,base,job,p); assert approve(c,base,submit(c,base,job,p)).status_code==200
    item=submit(c,base,job,request(p,d))
    monkeypatch.setattr(design_reviews,'evaluator_digest',lambda:'0'*64)
    assert approve(c,base,item).json()['error']['code']=='SNAPSHOT_CHANGED'
    replacement=submit(c,base,job,request(p,d))
    assert approve(c,base,replacement).status_code==200
    with connect() as conn:
        assert conn.execute('SELECT status FROM review_items WHERE id=%s',(item['id'],)).fetchone()['status']=='SUPERSEDED'
        assert conn.execute('SELECT closed_at FROM work_items WHERE review_id=%s',(item['id'],)).fetchone()['closed_at']


def test_cross_job_and_tampered_upstream_proof_rejected(review_project):
    from uuid import UUID

    from app.service import artifact_path
    _,c,_,base,job,p=review_project
    d,_=design(c,base,job,p); assert approve(c,base,submit(c,base,job,p)).status_code==200
    other=c.post(base+'/jobs',json={'name':'other'}).json()['id']
    revision=c.post(base+f'/jobs/{other}/revisions',json={'spec':{}},headers={'If-Match':'"0"'}).json()['id']
    assert c.post(base+f'/jobs/{other}/reviews',json={**request(p,d),'revision_id':revision}).status_code==404
    artifact_path(UUID(base.split('/')[-1]),UUID(p['evidence'][0]['artifact_id'])).write_text('changed')
    assert state(c,base,job,p)['blocking_reason']=='EVIDENCE_DIGEST_MISMATCH'
    assert c.post(base+f'/jobs/{job}/reviews',json=request(p,d)).status_code==409


def test_formal_design_author_cannot_review_own_design(review_project):
    a,c,uid,base,job,p=review_project
    designer,_,did=create_user(a,'designer',roles=['editor','reviewer'])
    assert c.put(base+f'/members/{did}',json={'roles':['editor','reviewer']}).status_code==200
    env=c.post(base+'/environments',json={'name':'Formal','mode':'PRODUCTION'}).json()['id']
    for person in (uid,did):
        assert c.put(base+f'/environments/{env}/grants/{person}',json={'actions':['review']}).status_code==200
    p={**p,'environment_id':env,'reviewer_id':did}
    d,_=design(c,base,job,p,designer)
    assert approve(designer,base,submit(c,base,job,p)).status_code==200
    item=submit(c,base,job,request(p,d))
    assert approve(designer,base,item).json()['error']['code']=='DISTINCT_PERSON_REQUIRED'
    independent,_,iid=create_user(a,'independent',roles=['reviewer'])
    assert c.put(base+f'/members/{iid}',json={'roles':['reviewer']}).status_code==200
    assert c.put(base+f'/environments/{env}/grants/{iid}',json={'actions':['review']}).status_code==200
    moved=c.post(base+f'/reviews/{item["id"]}/reassign',json={'reviewer_id':iid,'reason':'不同自然人覆核'},headers={'If-Match':'"1"'})
    assert moved.status_code==200,moved.text
    assert approve(independent,base,moved.json()).status_code==200


def test_count_meaning_requires_explicit_matching_confirmation_and_new_version(review_project):
    a,c,uid,base,job,p=review_project
    data=payload(c,base,job,p['revision_id'])
    data['design']['rules']=[{'id':'counts','op':'AGGREGATE','input':'input','requirement_ids':['R1'],
        'groups':['id'],'metrics':[{'op':'COUNT_ROWS','source':None,
            'output':field('row_count','INT64',nullable=False)}]}]
    data['design']['output']='counts'
    data['design']['target']['fields']=[field('id'),field('row_count','INT64',nullable=False)]
    result=save(c,base,job,data); assert result.status_code==201,result.text
    d=result.json(); route=base+f'/jobs/{job}/design'
    assert approve(c,base,submit(c,base,job,p)).status_code==200
    assert state(c,base,job,p)['blocking_reason']=='DESIGN_INTENT_REQUIRED'
    listed=c.get(route+'/intent'); assert listed.status_code==200
    assert listed.json()['metrics']==[{'rule_id':'counts','output':'row_count','operation':'COUNT_ROWS','source':None}]
    wrong=[{'rule_id':'counts','output':'row_count','meaning':'COUNT_NON_NULL'}]
    assert confirm_intent(c,base,job,d,wrong).json()['error']['code']=='DESIGN_INTENT_MISMATCH'
    assert confirm_intent(c,base,job,d,[]).json()['error']['code']=='DESIGN_INTENT_MISMATCH'
    correct=[{'rule_id':'counts','output':'row_count','meaning':'COUNT_ROWS'}]
    key={'If-Match':'"1"','Idempotency-Key':'intent-count'}
    body={'design_digest':d['design_digest'],'confirmed':True,'metrics':correct}
    saved=c.post(route+f'/revisions/{d["id"]}/intent',json=body,headers=key)
    assert saved.status_code==201,saved.text
    assert c.post(route+f'/revisions/{d["id"]}/intent',json=body,headers=key).json()==saved.json()
    assert c.post(route+f'/revisions/{d["id"]}/intent',json={**body,'metrics':wrong},headers=key).json()['error']['code']=='IDEMPOTENCY_MISMATCH'
    assert state(c,base,job,p)['ready']
    item=submit(c,base,job,request(p,d)); assert approve(c,base,item).status_code==200
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM design_intent_confirmations')
    replacement=save(c,base,job,data,1); assert replacement.status_code==201,replacement.text
    d2=replacement.json()
    assert state(c,base,job,p)['blocking_reason']=='DESIGN_INTENT_REQUIRED'
    assert c.post(route+f'/revisions/{d["id"]}/intent',json=body,headers={'If-Match':'"2"'}).json()['error']['code']=='DESIGN_CONTEXT_CHANGED'
    other=a.post('/api/projects',json={'name':'other-intent','owner_id':uid}).json()['id']
    assert c.get(f'/api/projects/{other}/jobs/{job}/design/intent').status_code==404
    assert confirm_intent(c,base,job,d2,correct).status_code==201
    assert state(c,base,job,p)['ready']
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.get(route+'/intent').status_code==403
    assert confirm_intent(c,base,job,d2,correct).status_code==403
