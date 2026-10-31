import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import design_versions, service
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from psycopg.types.json import Jsonb
from test_auth import admin, auth_env, create_user
from test_design_contract import field
from test_reviews import approve, review_project, submit
from test_source_contracts import CONTRACT
from test_uploads import source

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def payload(c,base,job,requirement,source_value=None,*,
            target_schema='synthetic',connection_ref='trial'):
    s=source_value or source(c,base,job)
    return {'requirement_revision_id':requirement,'design':{
        'requirements':[{'id':'R1','text':'保留來源欄位','acceptance':'id/amount 保持精確'}],
        'sources':[{'id':'input','source_id':s['source_id'],'contract_revision_id':s['id']}],
        'rules':[{'id':'output','op':'SELECT','input':'input','requirement_ids':['R1'],
                  'columns':[{'source':'id','target':'id'},{'source':'amount','target':'amount'}]}],
        'output':'output','target':{'connection_ref':connection_ref,'schema_name':target_schema,'table_name':'copied',
                                  'fields':[field('id'),field('amount','DECIMAL',precision=18,scale=2)]}}}


def save(c,base,job,data,version=0,key=None):
    headers={'If-Match':f'"{version}"'}
    if key: headers['Idempotency-Key']=key
    return c.post(base+f'/jobs/{job}/design/revisions',json=data,headers=headers)


def test_design_immutable_history_download_and_idempotency(review_project):
    a,c,_,base,job,review=review_project
    data=payload(c,base,job,review['revision_id']); route=base+f'/jobs/{job}/design'
    assert c.get(route).headers['ETag']=='"0"'
    first=save(c,base,job,data,key='first')
    assert first.status_code==201,first.text
    first=first.json(); assert first['static_preview']['execution_ready'] is False
    assert save(c,base,job,data,key='first').json()==first
    changed={**data,'design':{**data['design'],'target':{**data['design']['target'],'table_name':'changed'}}}
    assert save(c,base,job,changed,key='first').json()['error']['code']=='IDEMPOTENCY_MISMATCH'
    assert save(c,base,job,changed,1).status_code==201
    head=c.get(route).json(); assert head['version']==2 and not head['blocking_reasons']
    assert len(c.get(route+'/revisions').json())==2
    download=route+f'/revisions/{first["id"]}/download'
    raw=c.get(download)
    assert hashlib.sha256(raw.content).hexdigest()==first['design_digest']
    assert a.get(download).status_code==403
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('UPDATE design_revisions SET number=100')
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('DELETE FROM design_source_bindings')
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='design_saved'").fetchone()['n']==2


def test_stale_design_requirements_and_sources_preserve_drafts(review_project):
    _,c,_,base,job,review=review_project
    data=payload(c,base,job,review['revision_id']); route=base+f'/jobs/{job}/design'
    assert save(c,base,job,data).status_code==201
    stale=save(c,base,job,data,key='conflict')
    assert stale.json()['error']['code']=='DESIGN_VERSION_CONFLICT'
    replay=save(c,base,job,data,key='conflict')
    assert replay.status_code==409
    assert replay.json()['error']['code']==stale.json()['error']['code']
    assert replay.json()['error']['details']==stale.json()['error']['details']
    with connect() as conn:
        drafts=conn.execute("SELECT * FROM drafts WHERE reason='conflict'").fetchall()
        assert len(drafts)==1 and drafts[0]['spec']['kind']=='design'
        assert drafts[0]['spec']['design']['sources']==data['design']['sources']
    sid=data['design']['sources'][0]['source_id']
    assert c.post(base+f'/sources/{sid}/revisions',json={**CONTRACT,'description':'updated'},headers={'If-Match':'"1"'}).status_code==201
    assert 'SOURCE_CONTRACT_CHANGED' in c.get(route).json()['blocking_reasons']
    assert save(c,base,job,data,1).json()['error']['code']=='DESIGN_SOURCE_CHANGED'
    assert c.post(base+f'/jobs/{job}/revisions',json={'spec':{'requirements':'new'}},headers={'If-Match':'"1"'}).status_code==201
    assert 'REQUIREMENTS_CHANGED' in c.get(route).json()['blocking_reasons']
    assert save(c,base,job,data,1).json()['error']['code']=='DESIGN_REQUIREMENTS_CHANGED'


def test_cross_project_job_source_and_revoked_access_denied(review_project):
    a,c,uid,base,job,review=review_project
    data=payload(c,base,job,review['revision_id'])
    saved=save(c,base,job,data).json(); route=base+f'/jobs/{job}/design'
    other=a.post('/api/projects',json={'name':'other','owner_id':uid}).json()['id']
    assert c.get(f'/api/projects/{other}/jobs/{job}/design').status_code==404
    another=c.post(base+'/jobs',json={'name':'another'}).json()['id']
    assert c.get(base+f'/jobs/{another}/design/revisions/{saved["id"]}').status_code==404
    foreign=source(c,base,another)
    data['design']['sources'][0].update(source_id=foreign['source_id'],contract_revision_id=foreign['id'])
    assert save(c,base,job,data,1).status_code==404
    provider,_,pid=create_user(a,'provider',roles=['source_owner'])
    assert c.put(base+f'/members/{pid}',json={'roles':['source_owner']}).status_code==200
    assert save(provider,base,job,data,1).status_code==403
    assert c.put(base+f'/members/{uid}',json={'roles':[]}).status_code==200
    assert c.get(route).status_code==403
    assert c.get(route+f'/revisions/{saved["id"]}/download').status_code==403


def test_missing_required_source_invalidates_current_design(review_project):
    _,c,_,base,job,review=review_project
    data=payload(c,base,job,review['revision_id']); assert save(c,base,job,data).status_code==201
    source(c,base,job)
    assert 'DESIGN_REQUIRED_SOURCE_MISSING' in c.get(base+f'/jobs/{job}/design').json()['blocking_reasons']
    assert save(c,base,job,data,1).json()['error']['code']=='DESIGN_REQUIRED_SOURCE_MISSING'


def test_atomic_audit_failure_rolls_back_every_design_write(review_project,monkeypatch):
    _,c,uid,base,job,review=review_project
    data=payload(c,base,job,review['revision_id']); actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1])
    def fail(*args,**kwargs): raise RuntimeError('injected audit failure')
    monkeypatch.setattr(design_versions,'emit',fail)
    with pytest.raises(RuntimeError):
        service.command(actor,project,'atomic-design',data,
            lambda conn:design_versions.save(conn,actor,project,UUID(job),'"0"',data))
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM design_revisions').fetchone()
        assert not conn.execute('SELECT 1 FROM design_source_bindings').fetchone()
        assert conn.execute('SELECT design_version FROM jobs WHERE id=%s',(job,)).fetchone()['design_version']==0


def test_concurrent_design_save_only_one_wins(review_project):
    _,c,uid,base,job,review=review_project
    data=payload(c,base,job,review['revision_id']); actor=Actor(UUID(uid)); project=UUID(base.split('/')[-1])
    def attempt(_):
        try:
            return service.command(actor,project,str(uuid4()),data,
                lambda conn:design_versions.save(conn,actor,project,UUID(job),'"0"',data))[1]
        except DomainError as error: return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt,range(2)))==[201,409]


def test_design_change_preserves_s2_invalidates_s3_onward(review_project):
    _,c,_,base,job,p=review_project
    data=payload(c,base,job,p['revision_id'])
    review=submit(c,base,job,p); assert approve(c,base,review).status_code==200
    # Synthetic downstream review solely verifies invalidation scope; S3 stays blocked.
    rid=uuid4(); aid=uuid4()
    with connect() as conn:
        conn.execute('''INSERT INTO review_items(id,project_id,job_id,revision_id,environment_id,mode,stage,
            snapshot,fingerprint,submitted_by,assigned_to,status)
            SELECT %s,project_id,job_id,revision_id,environment_id,mode,3,%s,fingerprint,submitted_by,assigned_to,'APPROVED'
            FROM review_items WHERE id=%s''',(rid,Jsonb({}),review['id']))
        conn.execute('''INSERT INTO approvals(id,project_id,review_id,reviewer_id,reviewer_person_id,fingerprint,mode)
            SELECT %s,project_id,%s,reviewer_id,reviewer_person_id,fingerprint,mode FROM approvals WHERE review_id=%s''',(aid,rid,review['id']))
    assert save(c,base,job,data).status_code==201
    with connect() as conn:
        invalid=conn.execute('SELECT * FROM approval_invalidations').fetchall()
        assert len(invalid)==1 and invalid[0]['approval_id']==aid and invalid[0]['semantic_restart_stage']==3
        assert conn.execute('SELECT status FROM review_items WHERE id=%s',(review['id'],)).fetchone()['status']=='APPROVED'
    assert c.post(base+f'/jobs/{job}/reviews',json={**p,'stage':3}).json()['error']['code']=='DESIGN_EVIDENCE_SERVER_ONLY'


def test_database_rejects_cross_job_binding_even_with_valid_source_ids(review_project):
    _,c,_,base,job,p=review_project
    data=payload(c,base,job,p['revision_id']); row=save(c,base,job,data).json()
    other=c.post(base+'/jobs',json={'name':'other source owner'}).json()['id']
    foreign=source(c,base,other)
    with pytest.raises(psycopg.errors.ForeignKeyViolation),connect() as conn:
        conn.execute("""INSERT INTO design_source_bindings(project_id,job_id,design_revision_id,source_id,source_revision_id)
            VALUES (%s,%s,%s,%s,%s)""",(base.split('/')[-1],job,row['id'],foreign['source_id'],foreign['id']))
