import os
from uuid import UUID

import psycopg
import pytest
from app import execution_runs
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env, create_user
from test_execution_reviews import prepared
from test_reviews import approve, review_project, submit

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                              reason='PostgreSQL required')


def setup_run(review_project,tmp_path,admin,*,target_schema='synthetic',
              connection_ref='trial'):
    platform,_,_=admin
    owner,_,base,job,_,_,_,_,connection,body=prepared(
        review_project,tmp_path,target_schema=target_schema,
        connection_ref=connection_ref)
    s4=submit(owner,base,job,body)
    approval=approve(owner,base,s4)
    assert approval.status_code==200,approval.text
    operator,_,operator_id=create_user(platform,'run-operator',
                                       roles=['operator','data_reader'])
    assert owner.put(base+f'/members/{operator_id}',json={
        'roles':['operator','data_reader']}).status_code==200
    assert owner.put(base+f'/environments/{body["environment_id"]}/grants/{operator_id}',
                     json={'actions':['execute']}).status_code==200
    route=base+f'/jobs/{job}/runs'
    payload={'approval_id':approval.json()['id'],'fingerprint':s4['fingerprint']}
    return platform,owner,operator,operator_id,base,job,connection,s4,route,payload


def test_run_issuance_immutable_once_and_idempotent(review_project,tmp_path,admin,monkeypatch):
    platform,_,operator,_,base,_,_,s4,route,payload=setup_run(
        review_project,tmp_path,admin)
    headers={'Idempotency-Key':'run-once','If-Match':'"2"'}
    disabled=operator.post(route,json=payload,headers=headers)
    assert disabled.json()['error']['code']=='CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_RUN_ISSUANCE','enabled')
    assert operator.post(route,json=payload,headers={'If-Match':'"1"'}).json()['error']['code']=='S4_APPROVAL_STALE'
    issued=operator.post(route,json=payload,headers=headers)
    assert issued.status_code==201,issued.text
    row=issued.json()
    assert row['approval_id']==payload['approval_id']
    assert row['snapshot']['candidate_id']==s4['snapshot']['candidate_id']
    assert row['snapshot']['grant_policy']=='CONSUME_AT_WRITE_BOUNDARY'
    assert row['dispatch_ready'] is False and row['write_authorized'] is False
    assert row['grant_state']=='ISSUED'
    assert operator.post(route,json=payload,headers=headers).json()==row
    assert operator.post(route,json={**payload,'fingerprint':'0'*64},
                         headers=headers).json()['error']['code']=='IDEMPOTENCY_MISMATCH'
    assert operator.post(route,json=payload,headers={
        'If-Match':'"2"'}).json()['error']['code']=='RUN_ALREADY_ISSUED'
    assert operator.get(route+'/'+row['id']).json()==row
    assert platform.get(route+'/'+row['id']).status_code==403
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_runs').fetchone()['n']==1
        assert conn.execute('SELECT count(*) n FROM execution_grants').fetchone()['n']==1
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='run_grant_issued'").fetchone()['n']==1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='run_grant_issued'").fetchone()['n']==1
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='P4_EXECUTION'").fetchone()['n']==0
        execution_runs.eligible(conn,UUID(base.split('/')[-1]),UUID(row['id']))
    with pytest.raises(psycopg.errors.CheckViolation),connect() as conn:
        conn.execute('UPDATE execution_runs SET fingerprint=%s WHERE id=%s',
                     ('0'*64,row['id']))
    with pytest.raises(psycopg.errors.RaiseException),connect() as conn:
        conn.execute('DELETE FROM execution_grants WHERE run_id=%s',(row['id'],))


def test_run_current_authority_and_connection_rechecked(review_project,tmp_path,admin,monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUN_ISSUANCE','enabled')
    _,owner,operator,operator_id,base,_,connection,_,route,payload=setup_run(
        review_project,tmp_path,admin)
    project_id=UUID(base.split('/')[-1])
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=true')
    assert operator.post(route,json=payload,headers={
        'If-Match':'"2"'}).json()['error']['code']=='EXECUTION_PAUSED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=false')
    row=operator.post(route,json=payload,headers={'If-Match':'"2"'}).json()
    run_id=UUID(row['id'])
    with connect() as conn:
        execution_runs.eligible(conn,project_id,run_id)
    assert owner.put(base+f'/environments/{row["environment_id"]}/grants/{operator_id}',
                     json={'actions':[]}).status_code==200
    assert operator.get(route+'/'+row['id']).status_code==403
    with pytest.raises(DomainError) as revoked, connect() as conn:
        execution_runs.eligible(conn,project_id,run_id)
    assert revoked.value.code=='ENVIRONMENT_ACCESS_DENIED'
    assert owner.put(base+f'/environments/{row["environment_id"]}/grants/{operator_id}',
                     json={'actions':['execute']}).status_code==200
    revoke=owner.post(base+f'/environments/{row["environment_id"]}/connections/{connection["id"]}/revoke',
                      json={},headers={'If-Match':'"2"'})
    assert revoke.status_code==200,revoke.text
    with pytest.raises(DomainError) as changed, connect() as conn:
        execution_runs.eligible(conn,project_id,run_id)
    assert changed.value.code=='CONNECTION_NOT_ACTIVE'


def test_grant_cannot_reset_or_issue_twice(review_project,tmp_path,admin,monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUN_ISSUANCE','enabled')
    _,_,operator,_,base,_,_,_,route,payload=setup_run(review_project,tmp_path,admin)
    row=operator.post(route,json=payload,headers={'If-Match':'"2"'}).json()
    with connect() as conn:
        conn.execute("UPDATE execution_grants SET state='REVOKED' WHERE run_id=%s",
                     (row['id'],))
    with pytest.raises(psycopg.errors.RaiseException),connect() as conn:
        conn.execute("UPDATE execution_grants SET state='ISSUED' WHERE run_id=%s",
                     (row['id'],))
    with pytest.raises(DomainError) as unavailable, connect() as conn:
        execution_runs.eligible(conn,UUID(base.split('/')[-1]),UUID(row['id']))
    assert unavailable.value.code=='RUN_GRANT_UNAVAILABLE'


def test_password_reset_invalidates_issued_run(review_project,tmp_path,admin,monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUN_ISSUANCE','enabled')
    platform,_,operator,operator_id,base,_,_,_,route,payload=setup_run(
        review_project,tmp_path,admin)
    row=operator.post(route,json=payload,headers={'If-Match':'"2"'}).json()
    assert platform.post(f'/api/admin/users/{operator_id}/reset',json={}).status_code==200
    with pytest.raises(DomainError) as expired, connect() as conn:
        execution_runs.eligible(conn,UUID(base.split('/')[-1]),UUID(row['id']))
    assert expired.value.code=='SESSION_EXPIRED'
