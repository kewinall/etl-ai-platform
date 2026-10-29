import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from app import reviews, service, source_contracts
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_reviews import approve, review_project, submit
from test_source_contracts import CONTRACT

__all__=['admin','auth_env','review_project']
pytestmark=pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def test_source_change_supersedes_pending_and_invalidates_approval(review_project):
    a,c,_,base,job,payload=review_project
    item=submit(c,base,job,payload)
    assert 'source_contracts' not in item['snapshot']
    created=c.post(base+f'/jobs/{job}/sources',json=CONTRACT)
    assert created.status_code==201,created.text
    sid=created.json()['source_id']
    assert approve(c,base,item).status_code==409
    new=submit(c,base,job,payload)
    assert new['snapshot']['source_contracts'][0]['revision_id']==created.json()['id']
    assert approve(c,base,new).status_code==200
    assert a.get(base+f'/sources/{sid}').status_code==403
    saved=c.post(base+f'/sources/{sid}/revisions',json={**CONTRACT,'description':'新欄位說明'},headers={'If-Match':'"1"'})
    assert saved.status_code==201,saved.text
    with connect() as conn:
        invalidation=conn.execute('SELECT * FROM approval_invalidations').fetchone()
        assert invalidation['reason']=='SOURCE_CONTRACT_CHANGED'
        assert invalidation['semantic_restart_stage']==2
    current=submit(c,base,job,payload)
    assert current['snapshot']['source_contracts'][0]['revision_id']==saved.json()['id']
    assert current['fingerprint']!=new['fingerprint']
    assert approve(c,base,current).status_code==200


def test_source_edit_approval_race_has_no_surviving_old_approval(review_project):
    _,c,uid,base,job,payload=review_project
    created=c.post(base+f'/jobs/{job}/sources',json=CONTRACT).json()
    item=submit(c,base,job,payload)
    pid=UUID(base.split('/')[-1]); actor=Actor(UUID(uid))
    def decide():
        try:
            with connect() as conn:
                reviews.approve(conn,actor,pid,UUID(item['id']),'"1"',item['fingerprint'])
            return 'approved'
        except DomainError as error:
            return error.code
    def edit():
        contract=source_contracts.ContractInput.model_validate({**CONTRACT,'description':'concurrent edit'}).model_dump()
        return service.command(actor,pid,str(uuid4()),{'race':'source'},
            lambda conn:source_contracts.save(conn,actor,pid,UUID(created['source_id']),'"1"',contract))
    with ThreadPoolExecutor(max_workers=2) as pool:
        approval=pool.submit(decide); saved=pool.submit(edit)
        assert saved.result()[1]==201
        assert approval.result() in ('approved','STALE_REVIEW')
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM approvals a LEFT JOIN approval_invalidations i ON i.approval_id=a.id WHERE i.approval_id IS NULL').fetchone()
