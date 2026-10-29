import hashlib
import os

import psycopg
import pytest
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_design_versions import payload as design_payload
from test_design_versions import save as save_design
from test_reviews import review_project

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def plan(source_id):
    return {'cases':[
        {'id':'positive','purpose':'精確保留金額','requirement_ids':['R1'],
         'samples':{source_id:[{'id':'001','amount':'10.25'}]},
         'expected':{'kind':'ROWS','rows':[{'id':'001','amount':'10.25'}]}},
        {'id':'negative','purpose':'拒絕無效金額','requirement_ids':['R1'],
         'samples':{source_id:[{'id':'002','amount':'invalid'}]},
         'expected':{'kind':'ERROR','code':'DECIMAL_INVALID'}}]}


def setup(c,base,job,p):
    d=design_payload(c,base,job,p['revision_id'])
    design=save_design(c,base,job,d); assert design.status_code==201,design.text
    data={'design_revision_id':design.json()['id'],'plan':plan(d['design']['sources'][0]['source_id'])}
    return base+f'/jobs/{job}/testset',data,d


def save(c,route,data,version=0,key=None):
    headers={'If-Match':f'"{version}"'}
    if key: headers['Idempotency-Key']=key
    return c.post(route+'/revisions',json=data,headers=headers)


def confirm(c,route,row,env,version=1,**changes):
    url=route+f'/revisions/{row["id"]}'
    context=c.get(url+'/confirmation-context',params={'environment_id':env})
    assert context.status_code==200,context.text
    return c.post(url+'/confirm',json={'environment_id':env,'fingerprint':context.json()['fingerprint'],
                  'acknowledged':True,**changes},headers={'If-Match':f'"{version}"'})


def test_versioned_answers_confirmation_and_download(review_project):
    a,c,_,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    first=save(c,route,data,key='first'); assert first.status_code==201,first.text
    row=first.json(); assert save(c,route,data,key='first').json()==row
    raw=c.get(route+f'/revisions/{row["id"]}/download')
    assert hashlib.sha256(raw.content).hexdigest()==row['digest']
    assert a.get(route+f'/revisions/{row["id"]}/download').status_code==403
    assert confirm(c,route,row,p['environment_id'],acknowledged=False).status_code==422
    result=confirm(c,route,row,p['environment_id']); assert result.status_code==201,result.text
    assert confirm(c,route,row,p['environment_id']).status_code==200
    state=c.get(route+f'/revisions/{row["id"]}/confirmation-context',params={'environment_id':p['environment_id']}).json()
    assert state['evaluation_status']=='NOT_RUN' and not state['blocking_reasons']
    assert state['confirmation']['id']==result.json()['id']
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='oracle_confirmed'").fetchone()['n']==1
    for table in ['testset_revisions','oracle_confirmations']:
        with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
            conn.execute(f'DELETE FROM {table}')


def test_sample_access_revocation_blocks_reads_and_idempotent_replay(review_project):
    _,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    row=save(c,route,data,key='sample-save').json()
    assert c.get(route+f'/revisions/{row["id"]}/download').status_code==200
    assert c.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','reviewer']}).status_code==200
    for url in (route,route+'/revisions',route+f'/revisions/{row["id"]}',
                route+f'/revisions/{row["id"]}/download',
                route+f'/revisions/{row["id"]}/confirmation-context?environment_id={p["environment_id"]}',
                base+f'/jobs/{job}/evaluations'):
        assert c.get(url).json()['error']['code']=='SOURCE_DATA_ACCESS_DENIED'
    assert save(c,route,data,key='sample-save').json()['error']['code']=='SOURCE_DATA_ACCESS_DENIED'
    assert c.get(base+f'/jobs/{job}/sources').status_code==200
    assert c.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','reviewer','data_reader']}).status_code==200
    assert save(c,route,data,key='sample-save').json()['id']==row['id']


def test_stale_answers_preserve_draft_and_invalidate_confirmation_context(review_project):
    _,c,_,base,job,p=review_project
    route,data,d=setup(c,base,job,p); row=save(c,route,data).json()
    assert confirm(c,route,row,p['environment_id']).status_code==201
    stale=save(c,route,data,key='stale'); assert stale.status_code==409
    assert stale.json()['error']['details']==save(c,route,data,key='stale').json()['error']['details']
    data['plan']['cases'][0]['expected']['rows'][0]['amount']='20.50'
    assert save(c,route,data,1).json()['error']['code']=='ORACLE_CHANGE_REASON_REQUIRED'
    data['change_reason']='人工修正金額預期答案'
    changed=save(c,route,data,1); assert changed.status_code==201,changed.text
    assert changed.json()['change_reason']=='人工修正金額預期答案'
    assert confirm(c,route,row,p['environment_id'],2).status_code==409
    assert save_design(c,base,job,d,1).status_code==201
    assert save(c,route,data,2).json()['error']['code']=='TESTSET_DESIGN_CHANGED'
    with connect() as conn:
        drafts=conn.execute("SELECT * FROM drafts WHERE reason='conflict'").fetchall()
        assert len(drafts)==2 and all(x['spec']['kind']=='testset' for x in drafts)


def test_incomplete_coverage_can_save_but_cannot_confirm(review_project):
    _,c,_,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    data['plan']['cases']=data['plan']['cases'][:1]
    row=save(c,route,data); assert row.status_code==201,row.text
    result=confirm(c,route,row.json(),p['environment_id'])
    assert result.status_code==409 and 'NEGATIVE_CASE_REQUIRED' in result.json()['error']['details']['reasons']
    data['plan']['cases'][0]['expected']['rows'][0]['amount']='not-a-number'
    assert save(c,route,data,1).status_code==422
    data['plan']['cases'][0]['expected']={'kind':'ERROR','code':'PREVIEW_TIME_LIMIT'}
    assert save(c,route,data,1).status_code==422


def test_expected_csv_import_is_preview_only_and_preserves_exact_values(review_project):
    a,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    endpoint=route+'/expected-import-preview'
    content='amount,id\n10.250,001\n'
    response=c.post(endpoint,json={'design_revision_id':data['design_revision_id'],
        'filename':'answers.csv','content':content})
    assert response.status_code==200,response.text
    parsed=response.json()
    assert parsed['rows']==[{'id':'001','amount':'10.25'}]
    assert parsed['row_count']==1 and parsed['design_revision_id']==data['design_revision_id']
    assert c.get(route).json()['version']==0
    for bad,code in [('wrong,id\n10,001\n','ORACLE_IMPORT_COLUMNS'),
                     ('id,amount\n001,not-a-decimal\n','DECIMAL_INVALID')]:
        result=c.post(endpoint,json={'design_revision_id':data['design_revision_id'],
            'filename':'answers.csv','content':bad})
        assert result.status_code==422 and result.json()['error']['code']==code
    assert a.post(endpoint,json={'design_revision_id':data['design_revision_id'],
        'filename':'answers.csv','content':content}).status_code==403
    other=c.post(base+'/jobs',json={'name':'other-oracle-import'}).json()['id']
    assert c.post(base+f'/jobs/{other}/testset/expected-import-preview',json={
        'design_revision_id':data['design_revision_id'],'filename':'answers.csv','content':content}).status_code==404
    assert c.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','reviewer']}).status_code==200
    assert c.post(endpoint,json={'design_revision_id':data['design_revision_id'],
        'filename':'answers.csv','content':content}).json()['error']['code']=='SOURCE_DATA_ACCESS_DENIED'


def test_formal_requires_distinct_person_and_environment_grant(review_project):
    a,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p); row=save(c,route,data).json()
    env=c.post(base+'/environments',json={'name':'Formal','mode':'PRODUCTION'}).json()['id']
    assert c.put(base+f'/environments/{env}/grants/{uid}',json={'actions':['review']}).status_code==200
    assert confirm(c,route,row,env).json()['error']['code']=='DISTINCT_PERSON_REQUIRED'
    other,_,oid=create_user(a,'independent',roles=['reviewer','data_reader'])
    assert c.put(base+f'/members/{oid}',json={'roles':['reviewer','data_reader']}).status_code==200
    assert confirm(other,route,row,env).status_code==403
    assert c.put(base+f'/environments/{env}/grants/{oid}',json={'actions':['review']}).status_code==200
    r=confirm(other,route,row,env); assert r.status_code==201,r.text
    assert r.json()['mode']=='PRODUCTION'
    assert c.put(base+f'/members/{oid}',json={'roles':[]}).status_code==200
    assert other.get(route+f'/revisions/{row["id"]}/download').status_code==403


def test_cross_job_scope_and_same_person_alias_denied(review_project):
    a,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p); row=save(c,route,data).json()
    other=c.post(base+'/jobs',json={'name':'other'}).json()['id']
    wrong=base+f'/jobs/{other}/testset'
    assert save(c,wrong,data).status_code==404
    assert c.get(wrong+f'/revisions/{row["id"]}/download').status_code==404
    with connect() as conn:
        person=str(conn.execute('SELECT person_id FROM users WHERE id=%s',(uid,)).fetchone()['person_id'])
    alias,_,aid=create_user(a,'alias-reviewer',roles=['reviewer','data_reader'],person_id=person)
    assert c.put(base+f'/members/{aid}',json={'roles':['reviewer','data_reader']}).status_code==200
    env=c.post(base+'/environments',json={'name':'Formal alias','mode':'PRODUCTION'}).json()['id']
    assert c.put(base+f'/environments/{env}/grants/{aid}',json={'actions':['review']}).status_code==200
    assert confirm(alias,route,row,env).json()['error']['code']=='DISTINCT_PERSON_REQUIRED'


def test_confirmation_audit_failure_rolls_back_and_concurrency_is_unique(review_project,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import UUID, uuid4

    from app import service, testsets
    from app.access import Actor
    _,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p); row=save(c,route,data).json()
    actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1]); jid=UUID(job)
    rid=UUID(row['id']); env=UUID(p['environment_id'])
    with connect() as conn: fingerprint=testsets.context(conn,project,jid,rid,env)['fingerprint']
    def attempt(_):
        return service.command(actor,project,str(uuid4()),{'fingerprint':fingerprint},
            lambda conn:testsets.confirm(conn,actor,project,jid,rid,env,fingerprint,'"1"'),roles={'reviewer'})[1]
    def fail(*args,**kwargs): raise RuntimeError('injected outbox failure')
    with monkeypatch.context() as patch:
        patch.setattr(testsets,'emit',fail)
        with pytest.raises(RuntimeError): attempt(0)
    with connect() as conn: assert not conn.execute('SELECT 1 FROM oracle_confirmations').fetchone()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt,range(2)))==[200,201]
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM oracle_confirmations').fetchone()['n']==1


def test_testset_change_preserves_s3_but_invalidates_s4(review_project):
    from uuid import uuid4

    from psycopg.types.json import Jsonb
    from test_reviews import approve, submit
    _,c,_,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    review=submit(c,base,job,p); assert approve(c,base,review).status_code==200
    ids={stage:(uuid4(),uuid4()) for stage in (3,4)}
    with connect() as conn:
        for stage,(rid,aid) in ids.items():
            conn.execute('''INSERT INTO review_items(id,project_id,job_id,revision_id,environment_id,mode,stage,
                snapshot,fingerprint,submitted_by,assigned_to,status)
                SELECT %s,project_id,job_id,revision_id,environment_id,mode,%s,%s,fingerprint,submitted_by,assigned_to,'APPROVED'
                FROM review_items WHERE id=%s''',(rid,stage,Jsonb({}),review['id']))
            conn.execute('''INSERT INTO approvals(id,project_id,review_id,reviewer_id,reviewer_person_id,fingerprint,mode)
                SELECT %s,project_id,%s,reviewer_id,reviewer_person_id,fingerprint,mode FROM approvals WHERE review_id=%s''',(aid,rid,review['id']))
    assert save(c,route,data).status_code==201
    with connect() as conn:
        invalid=conn.execute('SELECT * FROM approval_invalidations').fetchall()
        assert len(invalid)==1 and invalid[0]['approval_id']==ids[4][1] and invalid[0]['semantic_restart_stage']==4
        assert conn.execute('SELECT status FROM review_items WHERE id=%s',(ids[3][0],)).fetchone()['status']=='APPROVED'
