import hashlib
import os
from uuid import UUID, uuid4

import psycopg
import pytest
from app import evaluation_receipts, service
from app.access import Actor
from app.db import connect
from test_auth import admin, auth_env
from test_reviews import review_project
from test_testsets import confirm, save, setup

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def prepared(c,base,job,p):
    route,data,_=setup(c,base,job,p)
    row=save(c,route,data).json()
    context=c.get(route+f'/revisions/{row["id"]}/confirmation-context',params={'environment_id':p['environment_id']}).json()
    return route,row,{'testset_revision_id':row['id'],'environment_id':p['environment_id'],'fingerprint':context['fingerprint']}


def run(c,base,job,data,key=None):
    return c.post(base+f'/jobs/{job}/evaluations',json=data,
                  headers={'If-Match':'"1"','Idempotency-Key':key or str(uuid4())})


def test_real_evaluation_receipt_immutable_idempotent_download_and_scope(review_project):
    a,c,uid,base,job,p=review_project
    route,row,data=prepared(c,base,job,p)
    assert run(c,base,job,data).json()['error']['code']=='ORACLE_NOT_CONFIRMED'
    assert confirm(c,route,row,p['environment_id']).status_code==201
    result=run(c,base,job,data,'one'); assert result.status_code==201,result.text
    receipt=result.json(); assert receipt['status']=='PASS',receipt
    context=c.get(route+f'/revisions/{row["id"]}/confirmation-context',params={'environment_id':p['environment_id']}).json()
    assert context['evaluation_status']=='PASS' and context['latest_evaluation_id']==receipt['id']
    assert run(c,base,job,data,'one').json()==receipt
    assert run(c,base,job,{**data,'fingerprint':'0'*64},'one').json()['error']['code']=='IDEMPOTENCY_MISMATCH'
    url=base+f'/jobs/{job}/evaluations/{receipt["id"]}'
    assert c.get(url).json()['blocking_reasons']==[]
    raw=c.get(url+'/download'); assert hashlib.sha256(raw.content).hexdigest()==receipt['digest']
    assert a.get(url+'/download').status_code==403
    other=c.post(base+'/jobs',json={'name':'other'}).json()['id']
    assert c.get(base+f'/jobs/{other}/evaluations/{receipt["id"]}').status_code==404
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM evaluation_receipts')
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='sample_evaluation_completed'").fetchone()['n']==1
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.get(url+'/download').status_code==403


def test_failed_and_infrastructure_receipts_cannot_qualify(review_project,monkeypatch):
    _,c,_,base,job,p=review_project
    route,row,data=prepared(c,base,job,p)
    assert confirm(c,route,row,p['environment_id']).status_code==201
    monkeypatch.setattr(evaluation_receipts,'run_evaluation',lambda *args:{'completed':False,'code':'EVALUATION_TIMEOUT'})
    result=run(c,base,job,data); assert result.status_code==201,result.text
    receipt=result.json(); assert receipt['status']=='ERROR'
    detail=c.get(base+f'/jobs/{job}/evaluations/{receipt["id"]}').json()
    assert 'EVALUATION_NOT_PASSED' in detail['blocking_reasons']


def test_context_changes_and_audit_failure_do_not_create_receipt(review_project,monkeypatch):
    _,c,uid,base,job,p=review_project
    route,row,data=prepared(c,base,job,p)
    assert confirm(c,route,row,p['environment_id']).status_code==201
    assert run(c,base,job,{**data,'fingerprint':'0'*64}).status_code==409
    actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1])
    def fail(*args,**kwargs): raise RuntimeError('injected audit failure')
    with monkeypatch.context() as patch:
        patch.setattr(evaluation_receipts,'emit',fail)
        with pytest.raises(RuntimeError):
            service.command(actor,project,'atomic-eval',data,lambda conn:evaluation_receipts.run(
                conn,actor,project,UUID(job),UUID(row['id']),UUID(p['environment_id']),data['fingerprint'],'"1"'))
    with connect() as conn: assert not conn.execute('SELECT 1 FROM evaluation_receipts').fetchone()
    result=run(c,base,job,data).json()
    assert save(c,route,{'design_revision_id':row['design_revision_id'],'plan':row['plan']},1).status_code==201
    detail=c.get(base+f'/jobs/{job}/evaluations/{result["id"]}').json()
    assert 'TESTSET_SUPERSEDED' in detail['blocking_reasons']
    assert run(c,base,job,data).status_code==409


def test_global_admission_is_nonblocking(review_project):
    _,c,_,base,job,p=review_project
    route,row,data=prepared(c,base,job,p)
    assert confirm(c,route,row,p['environment_id']).status_code==201
    with connect() as conn: conn.execute('UPDATE queue_control SET paused=true')
    assert run(c,base,job,data).json()['error']['code']=='EVALUATION_PAUSED'
    with connect() as conn: conn.execute('UPDATE queue_control SET paused=false')
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('etl-ai-sample-evaluation',0))")
        assert run(c,base,job,data).json()['error']['code']=='EVALUATION_BUSY'
    assert run(c,base,job,data).json()['status']=='PASS'


def test_real_wrong_oracle_is_failed_and_evaluator_change_requires_recheck(review_project,monkeypatch):
    _,c,uid,base,job,p=review_project
    route,data,_=setup(c,base,job,p)
    data['plan']['cases'][0]['expected']['rows'][0]['amount']='99.99'
    row=save(c,route,data).json()
    assert confirm(c,route,row,p['environment_id']).status_code==201
    context=c.get(route+f'/revisions/{row["id"]}/confirmation-context',params={'environment_id':p['environment_id']}).json()
    data={'testset_revision_id':row['id'],'environment_id':p['environment_id'],'fingerprint':context['fingerprint']}
    receipt=run(c,base,job,data).json(); assert receipt['status']=='FAIL',receipt
    assert receipt['result']['report']['cases'][0]['comparison']['missing_rows']==1
    monkeypatch.setattr(evaluation_receipts,'evaluator_digest',lambda:'0'*64)
    detail=c.get(base+f'/jobs/{job}/evaluations/{receipt["id"]}').json()
    assert set(detail['blocking_reasons'])=={'EVALUATOR_CHANGED','EVALUATION_NOT_PASSED'}
    assert c.put(base+f'/environments/{p["environment_id"]}/grants/{uid}',json={'actions':[]}).status_code==200
    assert run(c,base,job,data).status_code==403
