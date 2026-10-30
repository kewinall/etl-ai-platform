"""P3 proposal queue never becomes a P1 synthetic worker command."""
import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import ai_proposals, ai_worker, queue
from app.access import Actor
from app.ai_gateway import Proposal, ProposalInput
from app.ai_transport import TransportUncertain
from app.contracts import DomainError, canonical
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


def candidate():
    return Proposal(version='p3-proposal-v1',summary='依 region 聚合合成資料。',
                    ambiguities=[],questions=[],proposed_rules=[{
                        'operation':'AGGREGATE','description':'各區域計數',
                        'evidence_refs':['requirements_text','synthetic_customers.region']}],
                    unsupported=[],evidence_refs=['requirements_text'])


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
    assert claimed['proposal_input']['data_policy']=='SYNTHETIC'
    assert claimed['input_digest']==row['input_digest']
    with connect() as conn:
        attempt=conn.execute('SELECT * FROM ai_proposal_attempts WHERE task_id=%s',(row['id'],)).fetchone()
        assert attempt['epoch']==claimed['epoch'] and attempt['model']=='fixed-test-model'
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


def test_candidate_result_is_fenced_and_immutable(queue_project):
    row=enqueue(queue_project)
    claimed=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    with pytest.raises(DomainError,match='lease'):
        ai_proposals.finish(claimed['id'],claimed['worker_id'],claimed['epoch'],'wrong',candidate())
    result=ai_proposals.finish(claimed['id'],claimed['worker_id'],claimed['epoch'],
                               claimed['lease_token'],candidate(),usage={'input_tokens':12,'output_tokens':7})
    assert result['status']=='SUCCEEDED' and result['approval'] is False and result['execution'] is False
    with connect() as conn:
        stored=conn.execute('SELECT * FROM ai_proposal_results WHERE task_id=%s',(row['id'],)).fetchone()
        assert stored['proposal_digest']==result['proposal_digest']
        assert stored['input_digest']==row['input_digest']
        assert stored['usage']['input_tokens']==12
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('UPDATE ai_proposal_results SET usage=NULL WHERE task_id=%s',(row['id'],))
    with pytest.raises(DomainError,match='失聯或 lease'):
        ai_proposals.finish(claimed['id'],claimed['worker_id'],claimed['epoch'],
                            claimed['lease_token'],candidate())


def test_changed_revision_cancels_candidate_without_result(queue_project):
    _,client,_,base,payload=queue_project
    row=enqueue(queue_project)
    claimed=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    changed=client.post(base+f"/jobs/{payload['job_id']}/revisions",headers={'If-Match':'"1"'},
                        json={'spec':{'source':'synthetic-changed'}})
    assert changed.status_code==201,changed.text
    with pytest.raises(DomainError,match='提案未保存'):
        ai_proposals.finish(claimed['id'],claimed['worker_id'],claimed['epoch'],
                            claimed['lease_token'],candidate())
    with connect() as conn:
        task=conn.execute('SELECT status,reconciliation FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()
        assert task=={'status':'CANCELLED','reconciliation':'STALE_REVISION'}
        assert not conn.execute('SELECT 1 FROM ai_proposal_results WHERE task_id=%s',(row['id'],)).fetchone()


def test_confirmed_failure_releases_slot_but_unknown_never_does(queue_project):
    row=enqueue(queue_project)
    claimed=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    with pytest.raises(DomainError,match='停止狀態未確認'):
        ai_proposals.fail(claimed['id'],claimed['worker_id'],claimed['epoch'],
                          claimed['lease_token'],'MODEL_PROCESS_UNKNOWN')
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='RUNNING'
    ai_proposals.fail(claimed['id'],claimed['worker_id'],claimed['epoch'],
                      claimed['lease_token'],'MODEL_INVOCATION_FAILED')
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='FAILED'
        assert conn.execute('SELECT code FROM ai_proposal_failures WHERE task_id=%s',(row['id'],)).fetchone()['code']=='MODEL_INVOCATION_FAILED'
    newer=enqueue(queue_project)
    active=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    assert active['id']==newer['id']
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(newer['id'],))
    with pytest.raises(DomainError,match='失聯或 lease'):
        ai_proposals.finish(active['id'],active['worker_id'],active['epoch'],
                            active['lease_token'],candidate())
    assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(newer['id'],)).fetchone()['status']=='UNKNOWN'


def test_confirmed_quota_failure_pauses_without_replaying(queue_project):
    first=enqueue(queue_project)
    claimed=queue.claim('AI',uuid4(),'AI_PROPOSAL')
    ai_proposals.fail(claimed['id'],claimed['worker_id'],claimed['epoch'],
                      claimed['lease_token'],'MODEL_QUOTA_REACHED')
    with connect() as conn:
        task=conn.execute('SELECT status,epoch FROM queue_tasks WHERE id=%s',(first['id'],)).fetchone()
        assert task=={'status':'PAUSED_AUTH_OR_QUOTA','epoch':1}
        assert conn.execute('SELECT code FROM ai_proposal_failures WHERE task_id=%s',
                            (first['id'],)).fetchone()['code']=='MODEL_QUOTA_REACHED'
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='ai_proposal_paused'").fetchone()['n']==1
    assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None
    with connect() as conn:
        assert conn.execute('SELECT epoch FROM queue_tasks WHERE id=%s',(first['id'],)).fetchone()['epoch']==1


def test_controller_heartbeats_and_persists_fake_provider_result(queue_project,monkeypatch):
    row=enqueue(queue_project)
    original=queue.worker_update
    heartbeats=[]

    def count(*args,**kwargs):
        heartbeats.append(1)
        return original(*args,**kwargs)

    monkeypatch.setattr(queue,'worker_update',count)

    class Provider:
        def ready(self):
            return True

        def call(self,request,model,cancel_event):
            import time
            assert request.data_policy=='SYNTHETIC' and model=='fixed-test-model'
            assert not cancel_event.is_set()
            deadline=time.monotonic()+2
            while not heartbeats and time.monotonic()<deadline:
                time.sleep(0.01)
            return candidate(),None

    assert ai_worker.run_once(Provider(),heartbeat_seconds=0.02)
    assert heartbeats
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='SUCCEEDED'
        assert conn.execute('SELECT usage FROM ai_proposal_results WHERE task_id=%s',(row['id'],)).fetchone()['usage'] is None


def test_controller_keeps_unknown_transport_slot(queue_project):
    row=enqueue(queue_project)

    class Provider:
        def ready(self):
            return True

        def call(self,request,model,cancel_event):
            raise TransportUncertain('fake disconnect')

    assert ai_worker.run_once(Provider(),heartbeat_seconds=0.02)
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='RUNNING'
        assert not conn.execute('SELECT 1 FROM ai_proposal_results WHERE task_id=%s',(row['id'],)).fetchone()
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(row['id'],))
    assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='UNKNOWN'


def test_controller_restart_keeps_queued_proposal_until_model_socket_ready(queue_project,tmp_path):
    row=enqueue(queue_project)
    socket_path=tmp_path/'model.sock'
    env={**os.environ,'ETL_AI_MODEL_SOCKET':str(socket_path)}
    command=[sys.executable,'-m','app.ai_worker','--once']
    before=subprocess.run(command,env=env,capture_output=True,text=True,timeout=10,check=False)
    assert before.returncode==0,before.stderr
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='QUEUED'

    def serve(listener):
        conn,_=listener.accept()
        with conn:
            body=bytearray()
            while b'\n' not in body:
                body.extend(conn.recv(65536))
            request=json.loads(body.partition(b'\n')[0])
            assert request['model']=='fixed-test-model'
            assert request['input_digest']==row['input_digest']
            assert request['input']['data_policy']=='SYNTHETIC'
            receipt={'version':'p3-model-response-v1','status':'ok','reaped':True,
                     'input_digest':row['input_digest'],
                     'proposal':candidate().model_dump(mode='json'),
                     'usage':{'input_tokens':3,'output_tokens':2}}
            conn.sendall(canonical(receipt)+b'\n')

    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(str(socket_path))
        listener.listen(1)
        listener.settimeout(10)
        with ThreadPoolExecutor(max_workers=1) as pool:
            response=pool.submit(serve,listener)
            restarted=subprocess.run(command,env=env,capture_output=True,text=True,
                                     timeout=10,check=False)
            response.result(timeout=10)
    assert restarted.returncode==0,restarted.stderr
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(row['id'],)).fetchone()['status']=='SUCCEEDED'
        receipt=conn.execute('SELECT input_digest,usage FROM ai_proposal_results WHERE task_id=%s',(row['id'],)).fetchone()
        assert receipt['input_digest']==row['input_digest']
        assert receipt['usage']=={'input_tokens':3,'output_tokens':2}
