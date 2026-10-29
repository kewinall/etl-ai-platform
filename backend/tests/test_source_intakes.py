import hashlib
import os
from uuid import UUID

import psycopg
import pytest
from app import ops_contract, service, source_intakes, uploads
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_reviews import review_project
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
