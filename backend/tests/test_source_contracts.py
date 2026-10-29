import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import service, source_contracts
from app.contracts import DomainError
from app.db import connect
from app.source_contracts import ContractInput
from pydantic import ValidationError
from test_data import fixture, job

__all__=['fixture']
CONTRACT={'name':'客戶','data_nature':'合成客戶資料','format':'CSV',
          'fields':[{'name':'id','type':'STRING','nullable':False},
                    {'name':'amount','type':'DECIMAL','precision':38,'scale':2}]}
pg=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


@pytest.mark.parametrize('change',[
    {'fields':[{'name':'x','type':'DECIMAL','precision':10,'scale':11}]},
    {'fields':[{'name':'x','type':'STRING','nullable':'true'}]},
    {'fields':[{'name':'x','type':'STRING','precision':2}]},
    {'fields':[{'name':'x','type':'DATE','format':'serial'}]},
    {'fields':[{'name':'x','type':'DATETIME','format':'ISO8601','timezone':'Bad/Zone'}]},
    {'fields':[{'name':'x','type':'STRING'},{'name':'x','type':'STRING'}]},
    {'data_nature':' '},{'description':'bad\x00text'},{'header_row':2},{'unknown':True},
    {'format':'XLSX','header_row':3,'last_row':2},
])
def test_invalid_contract_metadata(change):
    with pytest.raises((ValidationError,DomainError)):
        ContractInput.model_validate({**CONTRACT,**change})


def create(client,p,j,key=None):
    result=client.post(f'/api/projects/{p}/jobs/{j}/sources',json=CONTRACT,
                       headers={'Idempotency-Key':key or str(uuid4())})
    assert result.status_code==201,result.text
    return result.json()


@pg
def test_source_scope_immutability_idempotency_and_revoke(fixture):
    client,actor,p,other=fixture
    j=job(client,p)
    first=create(client,p,j,'source')
    assert create(client,p,j,'source')==first
    sid=first['source_id']; rid=first['id']
    route=f'/api/projects/{p}/sources/{sid}'
    assert client.get(route).headers['etag']=='"1"'
    assert client.get(route+'/revisions/'+rid).json()['digest']==first['digest']
    assert client.get(f'/api/projects/{other}/sources/{sid}').status_code==403
    with connect() as conn:
        conn.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['editor'])",(other,actor.id))
    assert client.get(f'/api/projects/{other}/sources/{sid}').status_code==404
    assert client.post(f'/api/projects/{other}/jobs/{j}/sources',json=CONTRACT,
                       headers={'Idempotency-Key':'cross'}).status_code==404
    with pytest.raises(psycopg.errors.ForeignKeyViolation),connect() as conn:
        conn.execute('INSERT INTO sources(id,project_id,job_id,created_by) VALUES (%s,%s,%s,%s)',
                     (uuid4(),other,j,actor.id))
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute("UPDATE source_revisions SET contract='{}' WHERE id=%s",(rid,))
    second=create(client,p,j)
    with pytest.raises(psycopg.errors.ForeignKeyViolation),connect() as conn:
        conn.execute('UPDATE sources SET head_revision_id=%s WHERE id=%s',(rid,second['source_id']))
    mismatch=client.post(f'/api/projects/{p}/jobs/{j}/sources',json={**CONTRACT,'name':'other'},
                         headers={'Idempotency-Key':'source'})
    assert mismatch.status_code==409
    with connect() as conn:
        conn.execute('DELETE FROM memberships WHERE project_id=%s',(p,))
    assert client.get(route).status_code==403
    assert client.get(route+'/revisions/'+rid).status_code==403
    assert client.post(f'/api/projects/{p}/jobs/{j}/sources',json=CONTRACT,
                       headers={'Idempotency-Key':'source'}).status_code==403


@pg
def test_source_conflict_draft_replay_and_history(fixture):
    client,_,p,_=fixture
    j=job(client,p); first=create(client,p,j)
    route=f'/api/projects/{p}/sources/{first["source_id"]}/revisions'
    assert client.post(route,json=CONTRACT,headers={'Idempotency-Key':'no-version'}).status_code==428
    assert client.post(route,json={**CONTRACT,'name':'new'},headers={'Idempotency-Key':'win','If-Match':'"1"'}).status_code==201
    data={**CONTRACT,'description':'保留衝突內容'}
    headers={'Idempotency-Key':'conflict','If-Match':'"1"'}
    conflict=client.post(route,json=data,headers=headers)
    assert conflict.status_code==409,conflict.text
    details=conflict.json()['error']['details']
    assert client.post(route,json=data,headers=headers).json()['error']['details']==details
    draft=client.get(f'/api/projects/{p}/drafts/{details["draft_id"]}').json()
    assert draft['spec']['source_contract']['description']=='保留衝突內容'
    rows=client.get(route).json()
    assert [r['number'] for r in rows]==[2,1]
    assert rows[1]['digest']==first['digest']


@pg
def test_source_concurrent_save_and_atomic_event(fixture,monkeypatch):
    client,actor,p,_=fixture
    j=job(client,p); first=create(client,p,j); sid=UUID(first['source_id'])
    def save(i):
        contract=ContractInput.model_validate({**CONTRACT,'name':str(i)}).model_dump()
        try:
            return service.command(actor,p,str(uuid4()),{'source':i},
                lambda c:source_contracts.save(c,actor,p,sid,'"1"',contract))[1]
        except DomainError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save,range(2)))==[201,409]
    def fail(*args,**kwargs):
        raise RuntimeError('outbox failure')
    with monkeypatch.context() as patch:
        patch.setattr(source_contracts,'emit',fail)
        with pytest.raises(RuntimeError):
            service.command(actor,p,'fail',{'fail':True},lambda c:source_contracts.create(c,actor,p,UUID(j),CONTRACT))
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM sources WHERE project_id=%s',(p,)).fetchone()['n']==1
        assert conn.execute('SELECT count(*) n FROM source_revisions WHERE project_id=%s',(p,)).fetchone()['n']==2
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE project_id=%s AND kind='source_contract_saved'",(p,)).fetchone()['n']==2
