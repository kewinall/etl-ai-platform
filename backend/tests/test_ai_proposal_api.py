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
    usage = user.get(path + '/usage')
    assert usage.status_code == 200
    assert usage.json()['requests'] == 1 and usage.json()['reported_usage'] == 1
    assert usage.json()['token_totals']['input_tokens'] == 12
    assert usage.json()['token_totals']['output_tokens'] == 8
    assert usage.json()['token_totals']['total_tokens'] is None
    changed = user.post(path.split('/ai-proposals')[0] + '/revisions',
                        headers={'If-Match':'"2"'},
                        json={'spec':{'ai_data_policy':'SYNTHETIC',
                                      'requirements':'依 region 和日計數。'}})
    assert changed.status_code == 201, changed.text
    stale = user.get(path + '/' + str(task['id'])).json()
    assert 'REVISION_CHANGED' in stale['blocking_reasons']
    assert stale['proposal_digest'] == candidate['proposal_digest']


def test_manual_retry_is_idempotent_bounded_and_preserves_input(queue_project):
    _, user, _, path, data = setup(queue_project)
    first = user.post(path, json=data, headers={'If-Match':'"2"'})
    assert first.status_code == 201, first.text
    first_id = first.json()['id']
    claimed = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    ai_proposals.fail(claimed['id'], claimed['worker_id'], claimed['epoch'],
                      claimed['lease_token'], 'MODEL_AUTH_REQUIRED')
    assert user.get(path + '/' + first_id).json()['status'] == 'PAUSED_AUTH_OR_QUOTA'
    retry_path = path + '/' + first_id + '/retry'
    payload = {'reason':'重新完成專用模型登入後人工重試',
               'acknowledge_possible_usage':True}
    key = str(uuid4())
    headers = {'If-Match':'"2"', 'Idempotency-Key':key}
    second = user.post(retry_path, json=payload, headers=headers)
    assert second.status_code == 201, second.text
    receipt = second.json()
    assert receipt['retry_of'] == first_id and receipt['retry_generation'] == 1
    assert user.post(retry_path, json=payload, headers=headers).json() == receipt
    changed = user.post(retry_path, json={**payload,'reason':'不同重試理由已達十字'},
                        headers=headers)
    assert changed.status_code == 409
    assert changed.json()['error']['code'] == 'IDEMPOTENCY_MISMATCH'
    assert user.post(retry_path, json=payload,
                     headers={**headers,'Idempotency-Key':str(uuid4())}).json()['error']['code'] == 'AI_RETRY_ALREADY_CREATED'
    with connect() as conn:
        original = conn.execute('SELECT * FROM ai_proposal_inputs WHERE task_id=%s',
                                (UUID(first_id),)).fetchone()
        child = conn.execute('SELECT * FROM ai_proposal_inputs WHERE task_id=%s',
                             (UUID(receipt['id']),)).fetchone()
        assert child['snapshot'] == original['snapshot']
        assert child['input_digest'] == original['input_digest']
        assert child['retry_of'] == UUID(first_id)
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='ai_proposal_retry_requested'").fetchone()['n'] == 1
    second_claim = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    ai_proposals.fail(second_claim['id'], second_claim['worker_id'], second_claim['epoch'],
                      second_claim['lease_token'], 'MODEL_INVOCATION_FAILED')
    third = user.post(path + '/' + receipt['id'] + '/retry', json=payload,
                      headers={'If-Match':'"2"','Idempotency-Key':str(uuid4())})
    assert third.status_code == 201 and third.json()['retry_generation'] == 2
    third_claim = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    ai_proposals.fail(third_claim['id'], third_claim['worker_id'], third_claim['epoch'],
                      third_claim['lease_token'], 'MODEL_TIMEOUT')
    capped = user.post(path + '/' + third.json()['id'] + '/retry', json=payload,
                       headers={'If-Match':'"2"','Idempotency-Key':str(uuid4())})
    assert capped.status_code == 409 and capped.json()['error']['code'] == 'AI_RETRY_LIMIT'
    usage = user.get(path + '/usage')
    assert usage.status_code == 200
    assert usage.json()['requests'] == 3 and usage.json()['failed'] == 2
    assert usage.json()['paused_auth_or_quota'] == 1
    assert usage.json()['unreported_usage'] == 3
    assert usage.json()['token_totals']['input_tokens'] is None


def test_retry_denies_unknown_stale_cross_project_and_unconfirmed_usage(queue_project):
    owner, user, uid, path, data = setup(queue_project)
    first = user.post(path, json=data, headers={'If-Match':'"2"'}).json()
    retry_path = path + '/' + first['id'] + '/retry'
    payload = {'reason':'已核對模型程序並確認人工重試',
               'acknowledge_possible_usage':True}
    headers = {'If-Match':'"2"','Idempotency-Key':str(uuid4())}
    assert user.post(retry_path, json={**payload,'acknowledge_possible_usage':False},
                     headers=headers).status_code == 422
    assert owner.get(path + '/usage').status_code == 403
    assert owner.post(retry_path, json=payload, headers=headers).status_code == 403
    pending = user.post(retry_path, json=payload, headers=headers)
    assert pending.status_code == 409 and pending.json()['error']['code'] == 'AI_RETRY_DENIED'
    task = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(task['id'],))
    assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None
    unknown = user.post(retry_path, json=payload, headers=headers)
    assert unknown.status_code == 409 and unknown.json()['error']['code'] == 'AI_RETRY_DENIED'
    second_project = owner.post('/api/projects', json={'name':'Retry isolation','owner_id':uid}).json()
    job_id = path.split('/jobs/')[1].split('/')[0]
    cross = user.post(f"/api/projects/{second_project['id']}/jobs/{job_id}/ai-proposals/{first['id']}/retry",
                      json=payload,headers=headers)
    assert cross.status_code == 404
    assert user.get(path + '/usage').json()['unknown'] == 1


def test_retry_rejects_old_revision_and_deterministic_failure(queue_project):
    _, user, _, path, data = setup(queue_project)
    first = user.post(path, json=data, headers={'If-Match':'"2"'}).json()
    task = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    ai_proposals.fail(task['id'],task['worker_id'],task['epoch'],task['lease_token'],
                      'MODEL_INPUT_INVALID')
    payload = {'reason':'確認輸入後再次要求模型分析', 'acknowledge_possible_usage':True}
    headers = {'If-Match':'"2"','Idempotency-Key':str(uuid4())}
    denied = user.post(path + '/' + first['id'] + '/retry', json=payload, headers=headers)
    assert denied.status_code == 409 and denied.json()['error']['code'] == 'AI_RETRY_DENIED'
    second = user.post(path, json=data, headers={'If-Match':'"2"'}).json()
    second_task = queue.claim('AI', uuid4(), 'AI_PROPOSAL')
    ai_proposals.fail(second_task['id'],second_task['worker_id'],second_task['epoch'],
                      second_task['lease_token'],'MODEL_AUTH_REQUIRED')
    changed = user.post(path.split('/ai-proposals')[0] + '/revisions',
                        headers={'If-Match':'"2"'},
                        json={'spec':{'ai_data_policy':'SYNTHETIC',
                                      'requirements':'重新描述合成資料需求'}})
    assert changed.status_code == 201
    stale = user.post(path + '/' + second['id'] + '/retry', json=payload,
                      headers={'If-Match':'"3"','Idempotency-Key':str(uuid4())})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'AI_REVISION_CHANGED'
