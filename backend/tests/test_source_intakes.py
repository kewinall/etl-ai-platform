import hashlib
import os
from uuid import UUID, uuid4

import psycopg
import pytest
from app import ops_contract, parser_dispatch, service, source_intakes, uploads
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from app.parse_worker import run_once
from app.parser_reconcile import reconcile
from test_auth import admin, auth_env, create_user
from test_reviews import review_project
from test_source_contracts import CONTRACT
from test_uploads import source

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')
RAW=b'id,amount\n001,10.25\n'


def begin(actor,project,job,raw=RAW,key='intake-begin'):
    data=source_intakes.IntakeInput(filename='customers.csv',format='CSV',size_bytes=len(raw),
                                    digest=hashlib.sha256(raw).hexdigest()).model_dump()
    return service.command(actor,project,key,{'operation':'begin_intake',**data},
                           lambda conn:source_intakes.begin(conn,actor,project,job,data),
                           roles=uploads.ROLES)


def sealed(actor,project,job,raw=RAW):
    intake,_=begin(actor,project,job,raw,key=str(uuid4()))
    with connect() as conn:
        source_intakes.append(conn,actor,project,intake['id'],0,raw)
        source_intakes.finalize(conn,actor,project,intake['id'])
    return intake


def test_intake_resume_hash_immutable_manifest_and_project_binding(review_project):
    a,_c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake,status=begin(actor,project,jid)
    assert status==201 and intake['status']=='UPLOADING'
    assert begin(actor,project,jid)[0]==intake
    with connect() as conn:
        assert source_intakes.get(conn,project,intake['id'])['received_bytes']==0
        with pytest.raises(DomainError) as error:
            source_intakes.get(conn,UUID(int=0),intake['id'])
        assert error.value.status==404
        with pytest.raises(DomainError) as error:
            source_intakes.finalize(conn,actor,project,intake['id'])
        assert error.value.code=='UPLOAD_INCOMPLETE'
    with connect() as conn:
        first=source_intakes.append(conn,actor,project,intake['id'],0,RAW[:7])
        assert first[0]['received_bytes']==7
    with connect() as conn:
        assert source_intakes.append(conn,actor,project,intake['id'],0,RAW[:7])==first
        with pytest.raises(DomainError) as error:
            source_intakes.append(conn,actor,project,intake['id'],0,b'changed')
        assert error.value.code=='CHUNK_MISMATCH'
        with pytest.raises(DomainError) as error:
            source_intakes.append(conn,actor,project,intake['id'],8,RAW[7:])
        assert error.value.details['received_bytes']==7
    with connect() as conn:
        source_intakes.append(conn,actor,project,intake['id'],7,RAW[7:])
        sealed,status=source_intakes.finalize(conn,actor,project,intake['id'])
        assert status==200 and sealed['status']=='QUEUED'
        assert source_intakes.path(sealed,sealed['original_id']).read_bytes()==RAW
    manifest=ops_contract.manifest()
    assert len(manifest['intake_blobs'])==3
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('UPDATE source_intakes SET expected_digest=%s WHERE id=%s',('0'*64,intake['id']))
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM intake_chunks WHERE intake_id=%s',(intake['id'],))
    assert a.get(base+f'/jobs/{job}/sources').status_code==403


def test_intake_and_contract_upload_share_global_slot(review_project):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    s=source(c,base,job)
    intake,_=begin(actor,project,jid)
    url=base+f'/sources/{s["source_id"]}/uploads'
    payload={'contract_revision_id':s['id'],'business_date':'2026-10-29','batch_code':'B01',
             'filename':'customers.csv','filename_confirmed':True,'size_bytes':len(RAW),
             'digest':hashlib.sha256(RAW).hexdigest()}
    assert c.post(url,json=payload).json()['error']['code']=='UPLOAD_BUSY'
    with connect() as conn:
        assert source_intakes.cancel(conn,actor,project,intake['id'])[0]['status']=='CANCELLED'
    upload=c.post(url,json=payload)
    assert upload.status_code==201,upload.text
    with pytest.raises(DomainError) as error,connect() as conn:
        data=source_intakes.IntakeInput(filename='customers.csv',format='CSV',size_bytes=len(RAW),
                                        digest=hashlib.sha256(RAW).hexdigest()).model_dump()
        source_intakes.begin(conn,actor,project,jid,data)
    assert error.value.code=='UPLOAD_BUSY'
    assert c.post(base+'/uploads/'+upload.json()['id']+'/cancel',json={}).status_code==200


def test_intake_input_limits_and_revoked_role(review_project):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    for value in ({'filename':'../data.csv','format':'CSV'},
                  {'filename':'data.xlsx','format':'CSV'},
                  {'filename':'data.xlsx','format':'XLSX','size_bytes':100_000_001},
                  {'filename':'data.csv','format':'CSV','sheet_name':'Data'}):
        with pytest.raises(ValueError):
            source_intakes.IntakeInput(**{'size_bytes':len(RAW),
                'digest':hashlib.sha256(RAW).hexdigest(),**value})
    intake,_=begin(actor,project,jid)
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    with pytest.raises(DomainError) as error,connect() as conn:
        source_intakes.append(conn,actor,project,intake['id'],0,RAW)
    assert error.value.status==403


def test_intake_api_accepts_exact_size_limits_and_rejects_excess(review_project):
    _,c,_,base,job,_=review_project
    route=base+f'/jobs/{job}/intakes'
    digest='0'*64
    for format,limit in (('CSV',500_000_000),('XLSX',100_000_000)):
        payload={'filename':'limit.'+format.lower(),'format':format,
                 'size_bytes':limit,'digest':digest}
        accepted=c.post(route,json=payload)
        assert accepted.status_code==201,accepted.text
        assert accepted.json()['expected_bytes']==limit
        assert c.post(base+'/intakes/'+accepted.json()['id']+'/cancel',json={}).status_code==200
        assert c.post(route,json={**payload,'size_bytes':limit+1}).status_code==422


def test_file_first_two_user_roles_and_revocation(review_project,tmp_path):
    a,c,_,base,job,_=review_project
    provider,_,provider_id=create_user(a,'intake-provider',roles=['editor','data_reader','source_owner'])
    adopter,_,adopter_id=create_user(a,'intake-adopter',roles=['editor','data_reader','source_owner'])
    reader,_,reader_id=create_user(a,'intake-reader',roles=['editor'])
    for user_id,roles in ((provider_id,['editor','data_reader','source_owner']),
                          (adopter_id,['editor','data_reader','source_owner']),
                          (reader_id,['editor'])):
        assert c.put(base+f'/members/{user_id}',json={'roles':roles}).status_code==200
    begin_url=base+f'/jobs/{job}/intakes'
    payload={'filename':'customers.csv','format':'CSV','size_bytes':len(RAW),
             'digest':hashlib.sha256(RAW).hexdigest()}
    started=provider.post(begin_url,json=payload)
    assert started.status_code==201,started.text
    route=base+'/intakes/'+started.json()['id']
    assert reader.get(begin_url).status_code==200
    assert reader.put(route+'/chunks/0',content=RAW,
                      headers={'Content-Type':'application/octet-stream'}).status_code==403
    assert adopter.put(route+'/chunks/0',content=RAW,
                       headers={'Content-Type':'application/octet-stream'}).json()['error']['code']=='INTAKE_OWNER_REQUIRED'
    assert provider.put(route+'/chunks/0',content=RAW,
                        headers={'Content-Type':'application/octet-stream'}).status_code==200
    assert provider.post(route+'/finalize',json={}).status_code==200
    assert run_once(uuid4(),tmp_path/'discover')
    assert reader.get(route+'/discovery').status_code==200
    assert reader.get(route+'/download').status_code==403
    assert reader.get(route+'/adoption-context').status_code==403
    context=adopter.get(route+'/adoption-context')
    assert context.status_code==200 and context.json()['ready']
    contract={**CONTRACT,'owner_user_id':provider_id}
    adopted=adopter.post(route+'/adopt',json={'fingerprint':context.json()['fingerprint'],
        'acknowledged':True,'contract':contract,'business_date':'2026-10-29','batch_code':'B01'})
    assert adopted.status_code==201,adopted.text
    assert provider.get(route+'/download').content==RAW
    assert c.put(base+f'/members/{provider_id}',json={'roles':[]}).status_code==200
    assert provider.get(route+'/download').status_code==403


def test_intake_parser_receipt_is_immutable_and_no_contract_is_created(review_project,tmp_path):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    assert run_once(uuid4(),tmp_path/'scratch')
    with connect() as conn:
        row=source_intakes.get(conn,project,intake['id'])
        receipt=conn.execute('SELECT * FROM intake_validations WHERE intake_id=%s',(intake['id'],)).fetchone()
        attempt=conn.execute('SELECT * FROM parser_attempts WHERE intake_id=%s',(intake['id'],)).fetchone()
        assert row['status']=='VALID' and receipt['valid'] and attempt['status']=='COMPLETED'
        assert receipt['result']['result']['columns']==['id','amount']
        assert receipt['result']['result']['type_suggestions']['fields'][0]['type']=='STRING'
        assert 'preview' not in receipt['result']['result']
        assert not conn.execute('SELECT 1 FROM sources WHERE project_id=%s',(project,)).fetchone()
    assert c.get(base+f'/jobs/{job}/sources').json()==[]
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM intake_validations WHERE intake_id=%s',(intake['id'],))
    with pytest.raises(DomainError) as error:
        parser_dispatch.finish(attempt,receipt['result'])
    assert error.value.code=='PARSER_STALE_LEASE'


def test_intake_revoked_before_claim_gets_negative_receipt(review_project,tmp_path):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert run_once(uuid4(),tmp_path/'scratch')
    with connect() as conn:
        receipt=conn.execute('SELECT * FROM intake_validations WHERE intake_id=%s',(intake['id'],)).fetchone()
        assert not receipt['valid'] and receipt['result']['code']=='UPLOAD_AUTHORITY_CHANGED'


def test_intake_unknown_retains_slot_until_stopped_container_reconcile(review_project):
    _,_c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    attempt=parser_dispatch.claim(uuid4())['attempt']
    assert str(attempt['intake_id'])==intake['id'] and attempt['upload_id'] is None
    assert parser_dispatch.finish(attempt,{'valid':False,'code':'PARSER_PROCESS_FAILED'})['status']=='UNKNOWN'
    assert parser_dispatch.claim(uuid4()) is None
    with pytest.raises(DomainError) as error:
        parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
    assert error.value.code=='PARSER_STALE_LEASE'
    with connect() as conn:
        operator=conn.execute('SELECT id FROM users WHERE is_admin').fetchone()['id']
    proof=[{'project':'etl-ai-trial','service':'parser','running':False,'pid':0,
            'status':'exited','container':'synthetic-stopped'}]
    ops_contract.pause()
    assert reconcile(attempt['id'],attempt['epoch'],'Verified stopped intake worker',proof,operator)['status']=='ABANDONED'
    with connect() as conn:
        assert source_intakes.get(conn,project,intake['id'])['status']=='ABANDONED'
        assert not conn.execute('SELECT 1 FROM intake_validations WHERE intake_id=%s',(intake['id'],)).fetchone()
    ops_contract.resume()


def test_intake_heartbeat_expiry_retains_global_slot(review_project):
    _,_c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    attempt=parser_dispatch.claim(uuid4())['attempt']
    with connect() as conn:
        conn.execute("UPDATE parser_attempts SET heartbeat_at=clock_timestamp()-interval '61 seconds' WHERE id=%s",
                     (attempt['id'],))
    assert parser_dispatch.claim(uuid4()) is None
    assert not parser_dispatch.heartbeat(attempt)
    with pytest.raises(DomainError) as error:
        parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
    assert error.value.code=='PARSER_STALE_LEASE'
    with connect() as conn:
        row=conn.execute('SELECT status,error_code FROM parser_attempts WHERE id=%s',(attempt['id'],)).fetchone()
        assert row=={'status':'UNKNOWN','error_code':'HEARTBEAT_EXPIRED'}
        assert source_intakes.get(conn,project,intake['id'])['status']=='PARSING'


def test_file_first_intake_api_resumes_discovers_and_protects_original(review_project,tmp_path):
    a,c,uid,base,job,_=review_project
    begin_url=base+f'/jobs/{job}/intakes'
    payload={'filename':'customers.csv','format':'CSV','size_bytes':len(RAW),
             'digest':hashlib.sha256(RAW).hexdigest()}
    started=c.post(begin_url,json=payload,headers={'Idempotency-Key':'intake-api-start'})
    assert started.status_code==201,started.text
    intake=started.json(); route=base+'/intakes/'+intake['id']
    assert c.post(begin_url,json=payload,headers={'Idempotency-Key':'intake-api-start'}).json()==intake
    assert c.post(begin_url,json={**payload,'digest':'0'*64},
                  headers={'Idempotency-Key':'intake-api-start'}).json()['error']['code']=='IDEMPOTENCY_MISMATCH'
    assert c.get(begin_url).json()[0]['id']==intake['id']
    assert c.get(route+'/discovery').json()['receipt'] is None
    assert c.get(route+'/download').status_code==409
    def chunk(offset,raw,**extra):
        return c.put(route+f'/chunks/{offset}',content=raw,
                     headers={'Content-Type':'application/octet-stream',**extra})
    assert chunk(0,RAW[:7],Origin='http://untrusted.invalid').status_code==403
    assert chunk(0,RAW[:7],**{'X-CSRF-Token':'wrong'}).status_code==403
    assert c.put(route+'/chunks/0',json={}).status_code==415
    first=chunk(0,RAW[:7],**{'Idempotency-Key':'intake-api-part1'})
    assert first.status_code==200,first.text
    assert chunk(0,RAW[:7],**{'Idempotency-Key':'intake-api-part1'}).json()==first.json()
    assert chunk(0,b'changed',**{'Idempotency-Key':'intake-api-part1'}).status_code==409
    assert c.get(route).json()['received_bytes']==7
    assert chunk(7,RAW[7:]).status_code==200
    sealed=c.post(route+'/finalize',json={},headers={'Idempotency-Key':'intake-api-seal'})
    assert sealed.status_code==200 and sealed.json()['status']=='QUEUED'
    assert c.post(route+'/finalize',json={},headers={'Idempotency-Key':'intake-api-seal'}).json()==sealed.json()
    assert c.get(route+'/download').content==RAW
    assert run_once(uuid4(),tmp_path/'scratch')
    discovery=c.get(route+'/discovery').json()
    assert discovery['status']=='VALID' and discovery['receipt']['valid']
    assert discovery['receipt']['result']['result']['columns']==['id','amount']
    assert 'preview' not in discovery['receipt']['result']['result']
    assert discovery['contract_effect']=='NONE_UNTIL_HUMAN_SAVE'
    assert c.get(base+f'/jobs/{job}/sources').json()==[]
    reader,_,reader_id=create_user(a,'intake-structure-reader',roles=['editor'])
    assert c.put(base+f'/members/{reader_id}',json={'roles':['editor']}).status_code==200
    assert reader.get(route+'/discovery').status_code==200
    assert reader.get(route+'/download').status_code==403
    other=a.post('/api/projects',json={'name':'Intake other','owner_id':uid}).json()['id']
    wrong=f'/api/projects/{other}/intakes/{intake["id"]}'
    assert c.get(wrong).status_code==404
    assert c.get(wrong+'/download').status_code==403
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.get(route+'/discovery').status_code==403
    assert c.get(route+'/download').status_code==403
    assert c.post(route+'/finalize',json={},headers={'Idempotency-Key':'intake-api-seal'}).status_code==403


def test_human_adoption_reuses_exact_original_then_requires_owner_confirmation(review_project,tmp_path):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    assert run_once(uuid4(),tmp_path/'discover')
    route=base+'/intakes/'+intake['id']
    context=c.get(route+'/adoption-context')
    assert context.status_code==200 and context.json()['ready']
    contract={**CONTRACT,'owner_user_id':uid}
    data={'fingerprint':context.json()['fingerprint'],'acknowledged':True,'contract':contract,
          'business_date':'2026-10-29','batch_code':'B01'}
    assert c.post(route+'/adopt',json={**data,'acknowledged':False}).status_code==422
    assert c.post(route+'/adopt',json={**data,'fingerprint':'0'*64}).json()['error']['code']=='INTAKE_ADOPTION_CHANGED'
    assert c.post(route+'/adopt',json={**data,'contract':{**contract,'fields':contract['fields'][:1]}}).json()['error']['code']=='INTAKE_CONTRACT_MISMATCH'
    assert c.post(route+'/adopt',json={**data,'contract':{**contract,'owner_user_id':None}}).json()['error']['code']=='SOURCE_OWNER_REQUIRED'
    adopted=c.post(route+'/adopt',json=data,headers={'Idempotency-Key':'adopt-intake'})
    assert adopted.status_code==201,adopted.text
    result=adopted.json(); upload=result['upload']
    assert result['automatic_start'] is False and upload['status']=='QUEUED'
    assert upload['expected_digest']==intake['expected_digest']
    assert c.post(route+'/adopt',json=data,headers={'Idempotency-Key':'adopt-intake'}).json()==result
    assert c.post(route+'/adopt',json=data).json()['error']['code']=='INTAKE_ALREADY_ADOPTED'
    assert c.get(route+'/adoption-context').json()['ready'] is False
    with connect() as conn:
        current_intake=source_intakes.get(conn,project,intake['id'])
        source_row=uploads.get(conn,project,UUID(upload['id']))
        assert source_row['original_id']==current_intake['original_id']
        assert uploads.path(source_row,source_row['original_id'])==source_intakes.path(
            current_intake,source_row['original_id'])
        assert uploads.path(source_row,source_row['original_id']).read_bytes()==RAW
        assert conn.execute('SELECT count(*) n FROM source_uploads WHERE intake_id=%s',
                            (intake['id'],)).fetchone()['n']==1
    assert run_once(uuid4(),tmp_path/'validate')
    source_context=c.get(base+'/uploads/'+upload['id']+'/source-confirmation').json()
    assert source_context['ready'] and source_context['can_confirm']
    confirmation=c.post(base+'/uploads/'+upload['id']+'/source-confirmation',
                        json={'fingerprint':source_context['fingerprint'],'acknowledged':True})
    assert confirmation.status_code==201,confirmation.text
    assert confirmation.json()['snapshot']['source_digest']==intake['expected_digest']


def test_adoption_rechecks_original_and_current_authority(review_project,tmp_path):
    _,c,uid,base,job,_=review_project
    project=UUID(base.split('/')[-1]); actor=Actor(UUID(uid)); jid=UUID(job)
    intake=sealed(actor,project,jid)
    assert run_once(uuid4(),tmp_path/'discover')
    route=base+'/intakes/'+intake['id']
    fingerprint=c.get(route+'/adoption-context').json()['fingerprint']
    data={'fingerprint':fingerprint,'acknowledged':True,
          'contract':{**CONTRACT,'owner_user_id':uid},'business_date':'2026-10-29','batch_code':'B01'}
    with connect() as conn:
        row=source_intakes.get(conn,project,intake['id'])
        original=source_intakes.path(row,row['original_id'])
    original.chmod(0o600); original.write_bytes(b'tampered')
    assert c.post(route+'/adopt',json=data).json()['error']['code']=='UPLOAD_INTEGRITY'
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM source_uploads WHERE intake_id=%s',(intake['id'],)).fetchone()
        assert not conn.execute('SELECT 1 FROM sources WHERE project_id=%s',(project,)).fetchone()
    original.write_bytes(RAW)
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.post(route+'/adopt',json=data).status_code==403
