import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from app import ops_contract, parser_dispatch
from app.contracts import DomainError
from app.db import connect
from app.parse_worker import run_once
from test_auth import admin, auth_env, create_user
from test_reviews import review_project
from test_source_contracts import CONTRACT
from test_uploads import RAW, put, source, start

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def sealed(c,base,job,raw=RAW):
    s=source(c,base,job)
    u=start(c,base,s,raw)
    route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=raw).status_code==200
    assert c.post(route+'/finalize',json={}).status_code==200
    return s,u,route


def test_real_worker_receipt_permissions_and_immutability(review_project,tmp_path):
    a,c,uid,base,job,_=review_project
    _,u,route=sealed(c,base,job)
    assert run_once(uuid4(),tmp_path/'scratch')
    r=c.get(route+'/validation')
    assert r.status_code==200,r.text
    data=r.json()
    assert data['status']=='VALID',data
    assert data['receipt']['result']['result']['row_count']==1
    assert [item['type'] for item in data['receipt']['result']['result']['type_suggestions']['fields']]==['STRING','DECIMAL']
    assert 'lease_token' not in data['attempt']
    assert not run_once(uuid4(),tmp_path/'scratch')
    assert a.get(route+'/validation').status_code==403
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('UPDATE source_validations SET valid=false WHERE upload_id=%s',(u['id'],))
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.get(route+'/validation').status_code==403


def test_structure_and_masked_preview_remain_visible_without_sample_grant(review_project,tmp_path):
    a,c,_,base,job,_=review_project
    _,_,route=sealed(c,base,job)
    assert run_once(uuid4(),tmp_path/'scratch')
    limited,_,user_id=create_user(a,'limited',roles=['editor','data_reader'])
    assert c.put(base+f'/members/{user_id}',json={'roles':['editor']}).status_code==200
    assert limited.get(base+f'/jobs/{job}/sources').status_code==200
    masked=limited.get(route+'/validation')
    assert masked.status_code==200,masked.text
    assert masked.json()['sample_view']=='masked' and not masked.json()['can_reveal']
    assert masked.json()['receipt']['result']['result']['preview'][0]['amount']=='[遮蔽]'
    assert masked.json()['receipt']['result']['result']['type_suggestions']['fields'][1]['type']=='DECIMAL'
    assert limited.get(route+'/validation?reveal=true').json()['error']['code']=='SOURCE_DATA_ACCESS_DENIED'
    assert limited.get(route+'/download').status_code==403
    assert c.put(base+f'/members/{user_id}',json={'roles':['editor','data_reader']}).status_code==200
    original=limited.get(route+'/validation?reveal=true')
    assert original.status_code==200 and original.json()['sample_view']=='original'
    assert original.json()['receipt']['result']['result']['preview'][0]['amount']=='10.25'
    assert limited.get(route+'/download').content==b'id,amount\n001,10.25\n'
    assert c.put(base+f'/members/{user_id}',json={'roles':['editor']}).status_code==200
    assert limited.get(route+'/validation?reveal=true').status_code==403
    assert limited.get(route+'/download').status_code==403
    assert limited.get(route+'/validation').json()['receipt']['result']['result']['preview'][0]['amount']=='[遮蔽]'


def test_inferred_type_is_not_an_effective_contract_until_human_save(review_project,tmp_path):
    _,c,_,base,job,_=review_project
    first=c.post(base+f'/jobs/{job}/sources',json={**CONTRACT,'fields':[
        {'name':'id','type':'STRING','nullable':False},{'name':'amount','type':'STRING'}]})
    assert first.status_code==201,first.text
    source_id=first.json()['source_id']
    upload=start(c,base,first.json(),RAW)
    route=base+'/uploads/'+upload['id']
    assert put(c,route+'/chunks/0',content=RAW).status_code==200
    assert c.post(route+'/finalize',json={}).status_code==200
    assert run_once(uuid4(),tmp_path/'scratch')
    suggestion=c.get(route+'/validation').json()['receipt']['result']['result']['type_suggestions']
    assert suggestion['fields'][1]['type']=='DECIMAL'
    assert suggestion['contract_effect']=='NONE_UNTIL_HUMAN_SAVE'
    current=c.get(base+f'/sources/{source_id}').json()
    assert current['version']==1 and current['contract']['fields'][1]['type']=='STRING'
    saved=c.post(base+f'/sources/{source_id}/revisions',json=CONTRACT,headers={'If-Match':'"1"'})
    assert saved.status_code==201,saved.text
    assert c.get(base+f'/sources/{source_id}').json()['contract']['fields'][1]['type']=='DECIMAL'
    assert c.get(route).json()['contract_revision_id']==first.json()['id']


def test_single_claim_expiry_retains_slot_and_rejects_old_worker(review_project):
    _,c,_,base,job,_=review_project
    _,_,route=sealed(c,base,job)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(parser_dispatch.claim,[uuid4(),uuid4()]))
    assert sum(r is not None for r in results)==1
    attempt=next(r for r in results if r)['attempt']
    assert parser_dispatch.heartbeat(attempt)
    with connect() as conn:
        conn.execute("UPDATE parser_attempts SET heartbeat_at=clock_timestamp()-interval '61 seconds'")
    assert parser_dispatch.claim(uuid4()) is None
    assert not parser_dispatch.heartbeat(attempt)
    with pytest.raises(DomainError) as caught:
        parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
    assert caught.value.code=='PARSER_STALE_LEASE'
    assert c.get(route+'/validation').json()['status']=='UNKNOWN'
    assert ops_contract.pause()['active_or_unknown']==1
    with pytest.raises(RuntimeError,match='parser'):
        ops_contract.resume()


def test_pause_atomic_finish_and_bound_result(review_project,monkeypatch):
    _,c,_,base,job,_=review_project
    _,_,route=sealed(c,base,job)
    ops_contract.pause()
    assert parser_dispatch.claim(uuid4()) is None
    ops_contract.resume()
    attempt=parser_dispatch.claim(uuid4())['attempt']
    with pytest.raises(DomainError) as caught:
        parser_dispatch.finish(attempt,{'valid':True,'result':{'digest':'0'*64,'bytes':len(RAW),'row_count':1}})
    assert caught.value.code=='PARSER_RESULT_UNBOUND'
    def fail(*args,**kwargs):
        raise RuntimeError('injected outbox failure')
    with monkeypatch.context() as patch:
        patch.setattr(parser_dispatch,'emit',fail)
        with pytest.raises(RuntimeError):
            parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
    assert c.get(route+'/validation').json()['receipt'] is None
    assert c.get(route).json()['status']=='PARSING'
    assert parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})['status']=='INVALID'


def test_contract_change_during_parse_invalidates_receipt(review_project):
    _,c,_,base,job,_=review_project
    s,_,route=sealed(c,base,job)
    attempt=parser_dispatch.claim(uuid4())['attempt']
    assert c.post(base+f'/sources/{s["source_id"]}/revisions',json={**CONTRACT,'description':'changed'},headers={'If-Match':'"1"'}).status_code==201
    assert parser_dispatch.finish(attempt,{'valid':True,'result':{}})['status']=='INVALID'
    assert c.get(route+'/validation').json()['receipt']['result']['code']=='SOURCE_CONTRACT_CHANGED'


def test_crash_scratch_is_retained_and_blocks_new_parse(review_project,tmp_path):
    _,c,_,base,job,_=review_project
    _,_,route=sealed(c,base,job)
    scratch=tmp_path/'scratch'
    scratch.mkdir()
    evidence=scratch/'interrupted.sqlite'
    evidence.write_bytes(b'keep for operator inspection')
    assert run_once(uuid4(),scratch)
    state=c.get(route+'/validation').json()
    assert state['status']=='UNKNOWN' and state['receipt'] is None
    assert state['attempt']['error_code']=='PARSER_SCRATCH_RETAINED'
    assert evidence.read_bytes()==b'keep for operator inspection'


def test_infrastructure_failure_is_unknown_not_data_failure(review_project):
    _,c,_,base,job,_=review_project
    _,_,route=sealed(c,base,job)
    attempt=parser_dispatch.claim(uuid4())['attempt']
    assert parser_dispatch.finish(attempt,{'valid':False,'code':'PARSER_ISOLATION_UNAVAILABLE'})['status']=='UNKNOWN'
    assert c.get(route+'/validation').json()['receipt'] is None
    assert parser_dispatch.claim(uuid4()) is None


def test_explicit_reconcile_requires_pause_stop_and_epoch_no_replay(review_project):
    from app.parser_reconcile import reconcile
    _a,c,_,base,job,_=review_project
    with connect() as conn:
        operator=conn.execute('SELECT id FROM users WHERE is_admin').fetchone()['id']
    _,_,route=sealed(c,base,job)
    attempt=parser_dispatch.claim(uuid4())['attempt']
    parser_dispatch.finish(attempt,{'valid':False,'code':'PARSER_PROCESS_FAILED'})
    proof=[{'project':'etl-ai-trial','service':'parser','running':False,'pid':0,'status':'exited','container':'synthetic-stopped'}]
    with pytest.raises(DomainError) as caught:
        reconcile(attempt['id'],attempt['epoch'],'Confirmed stopped by operator',proof,operator)
    assert caught.value.code=='DISPATCH_PAUSE_REQUIRED'
    ops_contract.pause()
    for bad in ([],[{**proof[0],'running':True}],[{**proof[0],'pid':12}]):
        with pytest.raises(DomainError):
            reconcile(attempt['id'],attempt['epoch'],'Confirmed stopped by operator',bad,operator)
    with pytest.raises(DomainError):
        reconcile(attempt['id'],attempt['epoch']+1,'Confirmed stopped by operator',proof,operator)
    result=reconcile(attempt['id'],attempt['epoch'],'Confirmed stopped by operator',proof,operator)
    assert result['automatic_replay'] is False
    assert c.get(route).json()['status']=='ABANDONED'
    assert c.get(route+'/download').content==RAW
    assert c.get(route+'/validation').json()['receipt'] is None
    with pytest.raises(DomainError):
        reconcile(attempt['id'],attempt['epoch'],'Confirmed stopped by operator',proof,operator)
    with pytest.raises(DomainError):
        parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
    ops_contract.resume()
    assert parser_dispatch.claim(uuid4()) is None
    with connect() as conn:
        audit=conn.execute("SELECT * FROM audit_events WHERE kind='parser_reconciled'").fetchall()
        assert len(audit)==1 and audit[0]['actor_id']==operator
        assert audit[0]['payload']['operator']=='local_host'


def test_projects_rotate_and_each_project_preserves_fifo(review_project):
    a,c,uid,base,job,_=review_project
    other=a.post('/api/projects',json={'name':'Second queue','owner_id':uid}).json()['id']
    other_base=f'/api/projects/{other}'
    other_job=c.post(other_base+'/jobs',json={'name':'Second job'}).json()['id']
    # Earlier project has two queued uploads before the other project arrives.
    _,first,_=sealed(c,base,job)
    _,second,_=sealed(c,base,job)
    _,third,_=sealed(c,other_base,other_job)
    _,fourth,_=sealed(c,other_base,other_job)
    observed=[]
    for _ in range(4):
        claim=parser_dispatch.claim(uuid4())
        assert claim and claim['precheck_error'] is None
        observed.append(str(claim['upload']['id']))
        # This tests scheduling only; no successful parse evidence is fabricated.
        assert parser_dispatch.finish(claim['attempt'],{'valid':False,'code':'CSV_INVALID'})['status']=='INVALID'
    assert observed==[first['id'],third['id'],second['id'],fourth['id']]
    assert parser_dispatch.claim(uuid4()) is None


@pytest.mark.parametrize('when',['queued','running'])
@pytest.mark.parametrize('change',['membership','disabled','eligibility'])
def test_revocation_before_or_during_parse_never_creates_valid_receipt(review_project,when,change):
    a,c,uid,base,job,_=review_project
    _,u,_=sealed(c,base,job)
    claim=parser_dispatch.claim(uuid4()) if when=='running' else None
    if change=='membership':
        assert c.put(base+f'/members/{uid}',json={'roles':['reviewer']}).status_code==200
    else:
        assert a.put(f'/api/admin/users/{uid}',json={'active':change!='disabled','is_admin':False,
            'eligible_roles':[] if change=='eligibility' else ['project_admin','editor','reviewer']}).status_code==200
    if claim is None:
        claim=parser_dispatch.claim(uuid4())
        assert claim['precheck_error']=='UPLOAD_AUTHORITY_CHANGED'
    assert parser_dispatch.finish(claim['attempt'],{'valid':True,'result':{}})['status']=='INVALID'
    with connect() as conn:
        receipt=conn.execute('SELECT valid,result FROM source_validations WHERE upload_id=%s',(u['id'],)).fetchone()
        assert not receipt['valid'] and receipt['result']['code']=='UPLOAD_AUTHORITY_CHANGED'
        assert conn.execute('SELECT count(*) n FROM active_sources').fetchone()['n']==0
    assert parser_dispatch.claim(uuid4()) is None
