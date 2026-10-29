"""P3 proposal queue never becomes a P1 synthetic worker command."""
import os
from uuid import UUID, uuid4

import psycopg
import pytest
from app import queue
from app.access import Actor
from app.ai_gateway import ProposalInput
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env
from test_queue import queue_project

__all__ = ['admin','auth_env','queue_project']

pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def proposal(revision_digest):
    return ProposalInput(version='p3-proposal-input-v1',data_policy='SYNTHETIC',
                         revision_digest=revision_digest,
                         requirements_text='合成資料：依 region 分組計數。',
                         sources=[{'name':'synthetic_customers','fields':[
                             {'name':'region','type':'STRING'}]}])


def enqueue(queue_project, *, mutate=None):
    _,_,uid,base,payload=queue_project
    project_id=UUID(base.rsplit('/',1)[-1])
    job_id=UUID(payload['job_id'])
    revision_id=UUID(payload['revision_id'])
    environment_id=UUID(payload['environment_id'])
    with connect() as conn:
        digest=conn.execute('SELECT digest FROM revisions WHERE id=%s',(revision_id,)).fetchone()['digest']
        request=proposal(digest)
        if mutate:
            request=request.model_copy(update=mutate)
        return queue.enqueue_proposal(conn,Actor(UUID(uid)),project_id,job_id,revision_id,
                                      environment_id,request,'fixed-test-model')


def test_ai_proposal_is_immutable_and_test_worker_cannot_claim_or_finish(queue_project):
    row=enqueue(queue_project)
    with connect() as conn:
        stored=conn.execute('SELECT * FROM ai_proposal_inputs WHERE task_id=%s',(row['id'],)).fetchone()
        assert stored['input_digest']==row['input_digest']
        assert stored['snapshot']['data_policy']=='SYNTHETIC'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute("UPDATE ai_proposal_inputs SET model='changed' WHERE task_id=%s",(row['id'],))
    assert queue.claim('AI',uuid4()) is None
    claimed=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    assert claimed['id']==row['id']
    with pytest.raises(DomainError,match='不能完成 AI 提案'):
        queue.worker_update(claimed['id'],claimed['worker_id'],claimed['epoch'],claimed['lease_token'],finish=True)
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='RUNNING'
        assert not conn.execute('SELECT 1 FROM controlled_results WHERE task_id=%s',(row['id'],)).fetchone()
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(row['id'],))
    with pytest.raises(DomainError,match='工作已失聯'):
        queue.worker_update(claimed['id'],claimed['worker_id'],claimed['epoch'],claimed['lease_token'])
    assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='UNKNOWN'


def test_ai_proposal_rejects_changed_revision_and_non_synthetic_input(queue_project):
    with pytest.raises(DomainError,match='需求版本已改變'):
        enqueue(queue_project,mutate={'revision_digest':'0'*64})
    with pytest.raises(DomainError,match='提案輸入格式不正確'):
        enqueue(queue_project,mutate={'data_policy':'REAL'})
    with connect() as conn:
        assert conn.execute("SELECT count(*) n FROM queue_tasks WHERE purpose='AI_PROPOSAL'").fetchone()['n']==0
