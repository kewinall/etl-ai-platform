"""Project-bound AI proposal requests expose candidates without review authority."""
import os
from uuid import UUID, uuid4

import pytest
from app import ai_proposals, queue
from app.ai_gateway import Proposal
from app.db import connect
from test_auth import admin, auth_env
from test_queue import queue_project

__all__ = ['admin', 'auth_env', 'queue_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def setup(queue_project, *, policy='SYNTHETIC', requirements='依 region 分組計數。'):
    owner, user, uid, base, original = queue_project
    revision = user.post(base + f"/jobs/{original['job_id']}/revisions",
        headers={'If-Match':'"1"'},
        json={'spec':{'ai_data_policy':policy,'requirements':requirements,
                      'target':'synthetic_summary'}})
    assert revision.status_code == 201, revision.text
    path = base + f"/jobs/{original['job_id']}/ai-proposals"
    data = {'revision_id':revision.json()['id'],
            'environment_id':original['environment_id'],
            'synthetic_confirmed':True,
            'sources':[{'name':'synthetic_customers','fields':[
                {'name':'region','type':'STRING','description':'合成區域代碼'}]}]}
    return owner, user, uid, path, data


def test_request_is_versioned_idempotent_and_project_scoped(queue_project):
    owner, user, uid, path, data = setup(queue_project)
    key = str(uuid4())
    response = user.post(path, json=data,
        headers={'If-Match':'"2"','Idempotency-Key':key})
    assert response.status_code == 201, response.text
    task = response.json()
    assert task['model'] == 'gpt-6.1-sol'
    assert task['status'] == 'QUEUED'
    same = user.post(path, json=data,
        headers={'If-Match':'"2"','Idempotency-Key':key})
    assert same.status_code == 201 and same.json() == task
    changed = user.post(path, json={**data,'sources':[
        {'name':'synthetic_other','fields':[{'name':'region','type':'STRING'}]}]},
        headers={'If-Match':'"2"','Idempotency-Key':key})
    assert changed.status_code == 409
    assert changed.json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    with connect() as conn:
        stored = conn.execute('SELECT snapshot FROM ai_proposal_inputs WHERE task_id=%s',
                              (UUID(task['id']),)).fetchone()['snapshot']
        assert stored['requirements_text'] == '依 region 分組計數。'
        assert stored['data_policy'] == 'SYNTHETIC'
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='AI_PROPOSAL'").fetchone()['n'] == 1
    listing = user.get(path)
    assert listing.status_code == 200 and len(listing.json()) == 1
    detail = user.get(path + '/' + task['id'])
    assert detail.status_code == 200 and detail.json()['approval'] is False
    assert detail.json()['execution'] is False
    assert owner.get(path).status_code == 403
    assert owner.get(path + '/' + task['id']).status_code == 403
    other = owner.post('/api/projects', json={'name':'Other AI project',
                                               'owner_id':uid})
    assert other.status_code == 201, other.text
    job_id = path.split('/jobs/')[1].split('/')[0]
    cross = user.get(f"/api/projects/{other.json()['id']}/jobs/{job_id}/ai-proposals/{task['id']}")
    assert cross.status_code == 404
    base = path.split('/jobs/')[0]
    revoked = user.put(base + f'/members/{uid}', json={'roles':[]})
    assert revoked.status_code == 200, revoked.text
    assert user.get(path + '/' + task['id']).status_code == 403
    assert user.post(path, json=data,
                     headers={'If-Match':'"2"','Idempotency-Key':key}).status_code == 403


def test_request_rejects_stale_and_non_synthetic_input(queue_project):
    _, user, _, path, data = setup(queue_project)
    assert user.post(path, json=data).status_code == 428
    assert user.post(path, json=data, headers={'If-Match':'"1"'}).status_code == 409
    assert user.post(path, json={**data,'synthetic_confirmed':False},
                     headers={'If-Match':'"2"'}).status_code == 422
    assert user.post(path, json={**data,'sources':[
        {'name':'customer_data','fields':[{'name':'id','type':'STRING'}]}]},
        headers={'If-Match':'"2"'}).json()['error']['code'] == 'AI_SYNTHETIC_ONLY'
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='AI_PROPOSAL'").fetchone()['n'] == 0


def test_candidate_is_read_only_and_becomes_stale(queue_project):
    _, user, _, path, data = setup(queue_project)
    response = user.post(path, json=data, headers={'If-Match':'"2"'})
    assert response.status_code == 201, response.text
    task = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    proposal = Proposal(version='p3-proposal-v1',summary='按 region 計數',ambiguities=[],
                        questions=['NULL 是否列入計數？'],proposed_rules=[{
                            'operation':'AGGREGATE','description':'依 region 計數',
                            'evidence_refs':['requirements_text','synthetic_customers.region']}],
                        unsupported=[],evidence_refs=['requirements_text'])
    ai_proposals.finish(task['id'],task['worker_id'],task['epoch'],task['lease_token'],
                        proposal,{'input_tokens':12,'output_tokens':8})
    detail = user.get(path + '/' + str(task['id']))
    assert detail.status_code == 200
    candidate = detail.json()
    assert candidate['status'] == 'SUCCEEDED'
    assert candidate['proposal']['questions'] == ['NULL 是否列入計數？']
    assert candidate['usage'] == {'input_tokens':12,'output_tokens':8}
    assert candidate['blocking_reasons'] == []
    assert candidate['approval'] is False and candidate['execution'] is False
    changed = user.post(path.split('/ai-proposals')[0] + '/revisions',
                        headers={'If-Match':'"2"'},
                        json={'spec':{'ai_data_policy':'SYNTHETIC',
                                      'requirements':'依 region 和日計數。'}})
    assert changed.status_code == 201, changed.text
    stale = user.get(path + '/' + str(task['id'])).json()
    assert 'REVISION_CHANGED' in stale['blocking_reasons']
    assert stale['proposal_digest'] == candidate['proposal_digest']
