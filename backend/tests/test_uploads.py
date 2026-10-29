import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import ops_contract, service, uploads
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_data import fixture
from test_reviews import review_project
from test_source_contracts import CONTRACT

__all__=['admin','auth_env','fixture','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')
RAW=b'id,amount\n001,10.25\n'


def put(client,url,**kwargs):
    headers={'Content-Type':'application/octet-stream',**kwargs.pop('headers',{})}
    return client.put(url,headers=headers,**kwargs)


def source(c,base,job):
    r=c.post(base+f'/jobs/{job}/sources',json=CONTRACT)
    assert r.status_code==201,r.text
    return r.json()


def payload(s,raw=RAW):
    return {'contract_revision_id':s['id'],'business_date':'2026-10-29','batch_code':'B01',
            'filename':'customers.csv','filename_confirmed':True,'size_bytes':len(raw),'digest':hashlib.sha256(raw).hexdigest()}


def start(c,base,s,raw=RAW,**overrides):
    r=c.post(base+f'/sources/{s["source_id"]}/uploads',json={**payload(s,raw),**overrides})
    assert r.status_code==201,r.text
    return r.json()


def test_chunk_resume_replay_final_hash_download_manifest(review_project):
    _,c,_,base,job,_=review_project
    s=source(c,base,job); u=start(c,base,s); route=base+'/uploads/'+u['id']
    assert c.post(route+'/finalize',json={}).json()['error']['code']=='UPLOAD_INCOMPLETE'
    assert c.get(route+'/download').status_code==409
    first=put(c,route+'/chunks/0',content=RAW[:7],headers={'Idempotency-Key':'chunk1'})
    assert first.status_code==200,first.text
    assert put(c,route+'/chunks/0',content=RAW[:7],headers={'Idempotency-Key':'chunk1'}).json()==first.json()
    assert put(c,route+'/chunks/0',content=b'changed',headers={'Idempotency-Key':'chunk1'}).status_code==409
    assert put(c,route+'/chunks/0',content=b'changed').json()['error']['code']=='CHUNK_MISMATCH'
    assert put(c,route+'/chunks/8',content=RAW[7:]).json()['error']['details']['received_bytes']==7
    # A new request/client can recover the durable position after interruption.
    assert c.get(route).json()['received_bytes']==7
    assert put(c,route+'/chunks/7',content=RAW[7:]).status_code==200
    sealed=c.post(route+'/finalize',json={},headers={'Idempotency-Key':'seal'})
    assert sealed.status_code==200,sealed.text
    assert sealed.json()['status']=='QUEUED'
    assert c.post(route+'/finalize',json={},headers={'Idempotency-Key':'seal'}).json()==sealed.json()
    assert c.post(route+'/finalize',json={}).status_code==409
    assert c.get(route+'/download').content==RAW
    manifest=ops_contract.manifest()
    assert len(manifest['source_blobs'])==3
    assert put(c,route+'/chunks/0',content=RAW[:7]).status_code==409
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute("UPDATE source_uploads SET expected_digest=%s WHERE id=%s",('0'*64,u['id']))
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('UPDATE source_chunks SET byte_offset=99 WHERE upload_id=%s',(u['id'],))
    with connect() as conn:
        row=uploads.get(conn,UUID(base.split('/')[-1]),UUID(u['id']))
    path=uploads.path(row,row['original_id']); path.chmod(0o600); path.write_bytes(b'tampered')
    assert c.get(route+'/download').json()['error']['code']=='UPLOAD_INTEGRITY'
    with pytest.raises(RuntimeError,match='source blob integrity'):
        ops_contract.manifest()


def test_filename_dates_size_limits_single_slot_expiry_cancel(review_project):
    _,c,_,base,job,_=review_project
    s=source(c,base,job); url=base+f'/sources/{s["source_id"]}/uploads'
    for change in ({'business_date':'2026-02-30'},{'batch_code':'../bad'},{'filename':'../data.csv'},{'size_bytes':0}):
        assert c.post(url,json={**payload(s),**change}).status_code==422
    assert c.post(url,json={**payload(s),'filename_confirmed':False}).json()['error']['code']=='FILENAME_CONFIRMATION_REQUIRED'
    u=start(c,base,s)
    assert c.post(url,json=payload(s)).status_code==429
    route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=b'x'*(uploads.CHUNK_BYTES+1)).status_code==413
    with connect() as conn:
        conn.execute("UPDATE source_uploads SET last_activity_at=clock_timestamp()-interval '121 seconds' WHERE id=%s",(u['id'],))
    assert c.get(route).json()['status']=='EXPIRED'
    assert put(c,route+'/chunks/0',content=RAW).json()['error']['code']=='UPLOAD_EXPIRED'
    second=start(c,base,s)
    assert c.post(base+'/uploads/'+second['id']+'/cancel',json={}).status_code==200
    assert c.get(base+'/uploads/'+second['id']).json()['status']=='CANCELLED'
    # A recently active upload still expires at the absolute thirty-minute boundary.
    expired=uuid4()
    with connect() as conn:
        conn.execute('''INSERT INTO source_uploads(id,project_id,job_id,source_id,contract_revision_id,business_date,
            batch_code,filename,filename_confirmed,expected_bytes,expected_digest,created_by,created_at,last_activity_at)
            SELECT %s,project_id,job_id,source_id,contract_revision_id,business_date,batch_code,filename,
                filename_confirmed,expected_bytes,expected_digest,created_by,clock_timestamp()-interval '31 minutes',clock_timestamp()
            FROM source_uploads WHERE id=%s''',(expired,second['id']))
    assert c.get(base+f'/uploads/{expired}').json()['status']=='EXPIRED'
    assert put(c,base+f'/uploads/{expired}/chunks/0',content=RAW).json()['error']['code']=='UPLOAD_EXPIRED'


def test_source_owner_permissions_and_revocation(review_project):
    a,c,_,base,job,_=review_project
    s=source(c,base,job)
    provider,_,uid=create_user(a,'provider',roles=['source_owner'])
    assert c.put(base+f'/members/{uid}',json={'roles':['source_owner']}).status_code==200
    assert provider.post(base+'/jobs',json={'name':'forbidden'}).status_code==403
    u=start(provider,base,s); route=base+'/uploads/'+u['id']
    assert a.get(route).status_code==403
    assert put(provider,route+'/chunks/0',content=RAW,headers={'Origin':'http://untrusted.invalid'}).status_code==403
    assert put(provider,route+'/chunks/0',content=RAW,headers={'X-CSRF-Token':'wrong'}).status_code==403
    assert provider.put(route+'/chunks/0',json={}).status_code==415
    assert provider.post(base+'/jobs',content=b'{}',headers={'Content-Type':'application/octet-stream'}).status_code==415
    assert put(provider,route+'/chunks/0',content=RAW).status_code==200
    assert provider.post(route+'/finalize',json={}).status_code==200
    assert provider.get(route+'/download').content==RAW
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert provider.get(route+'/download').status_code==403
    assert provider.post(route+'/finalize',json={}).status_code==403


def test_cross_project_upload_ids_and_atomic_seal(review_project,monkeypatch):
    a,c,uid,base,job,_=review_project
    s=source(c,base,job); u=start(c,base,s); route=base+'/uploads/'+u['id']
    other=a.post('/api/projects',json={'name':'Other','owner_id':uid}).json()['id']
    wrong=f'/api/projects/{other}/uploads/{u["id"]}'
    assert c.get(wrong).status_code==404
    assert c.get(wrong+'/download').status_code==403
    assert c.put(f'/api/projects/{other}/members/{uid}',json={'roles':['project_admin','data_reader']}).status_code==200
    assert c.get(wrong+'/download').status_code==404
    assert put(c,wrong+'/chunks/0',content=RAW).status_code==404
    assert put(c,route+'/chunks/0',content=RAW).status_code==200
    def fail(*args,**kwargs):
        raise RuntimeError('injected audit failure')
    actor=Actor(UUID(uid)); pid=UUID(base.split('/')[-1]); upload_id=UUID(u['id'])
    with monkeypatch.context() as patch:
        patch.setattr(uploads,'emit',fail)
        with pytest.raises(RuntimeError):
            service.command(actor,pid,'fault-seal',{'seal':str(upload_id)},
                lambda conn:uploads.finalize(conn,actor,pid,upload_id),roles=uploads.ROLES)
    assert c.get(route).json()['original_id'] is None
    assert c.get(route).json()['status']=='UPLOADING'
    assert c.post(route+'/finalize',json={}).status_code==200
    assert c.get(route+'/download').content==RAW


def test_bad_digest_and_changed_contract_never_seal(review_project):
    _,c,_,base,job,_=review_project
    s=source(c,base,job); u=start(c,base,s,digest='0'*64); route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=RAW).status_code==200
    assert c.post(route+'/finalize',json={}).json()['error']['code']=='UPLOAD_DIGEST_MISMATCH'
    assert c.get(route).json()['original_id'] is None
    assert c.post(route+'/cancel',json={}).status_code==200
    u=start(c,base,s); route=base+'/uploads/'+u['id']
    assert put(c,route+'/chunks/0',content=RAW).status_code==200
    assert c.post(base+f'/sources/{s["source_id"]}/revisions',json={**CONTRACT,'description':'changed'},headers={'If-Match':'"1"'}).status_code==201
    assert c.post(route+'/finalize',json={}).json()['error']['code']=='SOURCE_CONTRACT_CHANGED'
    assert c.get(route).json()['status']=='UPLOADING'


def test_concurrent_upload_begin_only_one_slot(review_project):
    _,c,uid,base,job,_=review_project
    s=source(c,base,job); p=UUID(base.split('/')[-1]); actor=Actor(UUID(uid))
    def begin(i):
        try:
            return service.command(actor,p,str(uuid4()),{'begin':i},
                lambda conn:uploads.begin(conn,actor,p,UUID(s['source_id']),payload(s)),roles=uploads.ROLES)[1]
        except DomainError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(begin,range(2)))==[201,429]


def test_persist_original_for_independent_restore(fixture):
    _c,actor,p,_=fixture
    from app import source_contracts
    with connect() as conn:
        job,_=service.create_job(conn,actor,p,'restore upload')
        source,_=source_contracts.create(conn,actor,p,job['id'],CONTRACT)
        data={'contract_revision_id':str(source['id']),'business_date':'2026-10-29','batch_code':'RESTORE',
              'filename':'restore.csv','filename_confirmed':True,'size_bytes':len(RAW),'digest':hashlib.sha256(RAW).hexdigest()}
        upload,_=uploads.begin(conn,actor,p,source['source_id'],data)
        uploads.append(conn,actor,p,upload['id'],0,RAW)
        uploads.finalize(conn,actor,p,upload['id'])
    with connect() as conn:
        result=uploads.storage_manifest(conn)
        assert len(result)==2
        assert all(item['sha256']==hashlib.sha256(RAW).hexdigest() for item in result)
