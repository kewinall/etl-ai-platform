import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from app import queue
from app.contracts import DomainError
from app.db import connect
from test_auth import admin, auth_env, create_user

__all__ = ['admin','auth_env']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def setup_project(admin_client, user, uid, name='Queue'):
    p = admin_client.post('/api/projects',json={'name':name,'owner_id':uid}).json()['id']
    base = f'/api/projects/{p}'
    assert user.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','operator']}).status_code == 200
    env = user.post(base+'/environments',json={'name':'Trial','mode':'TRIAL'}).json()['id']
    assert user.put(base+f'/environments/{env}/grants/{uid}',json={'actions':['execute']}).status_code == 200
    job = user.post(base+'/jobs',json={'name':'Synthetic'}).json()['id']
    rev = user.post(base+f'/jobs/{job}/revisions',headers={'If-Match':'"0"'},json={'spec':{'source':'synthetic'}})
    assert rev.status_code == 201, rev.text
    return base, {'job_id':job,'revision_id':rev.json()['id'],'environment_id':env,'kind':'AI','purpose':'CONTROLLED_TEST'}


@pytest.fixture
def queue_project(admin):
    a, _, _ = admin
    c, _, uid = create_user(a,roles=['project_admin','editor','operator'])
    base, payload = setup_project(a,c,uid)
    return a,c,uid,base,payload


def add(c,base,payload):
    r = c.post(base+'/queue',json=payload)
    assert r.status_code == 201, r.text
    assert 'lease_digest' not in r.json()
    return r.json()['id']


def finish(t):
    queue.worker_update(t['id'],t['worker_id'],t['epoch'],t['lease_token'],finish=True)


def test_fair_fifo_and_global_slots(queue_project):
    a,c,uid,b1,p1 = queue_project
    b2,p2 = setup_project(a,c,uid,'Second')
    a1,a2 = add(c,b1,p1),add(c,b1,p1)
    b = add(c,b2,p2)
    with ThreadPoolExecutor(max_workers=6) as pool:
        claims = list(pool.map(lambda _:queue.claim('AI',uuid4()),range(6)))
    chosen = [t for t in claims if t]
    assert len(chosen) == 1 and str(chosen[0]['id']) == a1
    hop = add(c,b1,{**p1,'kind':'HOP'})
    ht = queue.claim('HOP',uuid4())
    assert str(ht['id']) == hop
    assert queue.claim('HOP',uuid4()) is None
    finish(ht)
    finish(chosen[0])
    second = queue.claim('AI',uuid4())
    assert str(second['id']) == b
    finish(second)
    third = queue.claim('AI',uuid4())
    assert str(third['id']) == a2
    finish(third)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM controlled_results').fetchone()['n'] == 4


def test_lost_worker_retains_slot_and_is_fenced(queue_project):
    _,c,_,base,p = queue_project
    tid = add(c,base,p)
    add(c,base,p)
    t = queue.claim('AI',uuid4())
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(tid,))
    with pytest.raises(DomainError,match='工作已失聯'):
        finish(t)
    assert queue.claim('AI',uuid4()) is None
    response = c.get(base+'/queue').json()
    assert next(r for r in response['items'] if r['id']==tid)['status'] == 'UNKNOWN'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM controlled_results').fetchone()['n'] == 0
    r = c.post(base+f'/queue/{tid}/reconcile-test',json={'reason':'核對受控測試無外部寫入，結束失聯工作。'})
    assert r.status_code == 200, r.text
    with pytest.raises(DomainError):
        finish(t)
    next_task = queue.claim('AI',uuid4())
    assert str(next_task['id']) != tid
    finish(next_task)


def test_queue_authority_idempotency_quota_and_not_ready(queue_project):
    a,c,uid,base,p = queue_project
    assert a.get(base+'/queue').status_code == 403
    assert c.post(base+'/queue',json={**p,'purpose':'EXECUTE'}).status_code == 409
    key = str(uuid4())
    r = c.post(base+'/queue',json=p,headers={'Idempotency-Key':key})
    assert r.status_code == 201
    assert c.post(base+'/queue',json=p,headers={'Idempotency-Key':key}).json() == r.json()
    assert c.post(base+'/queue',json={**p,'kind':'HOP'},headers={'Idempotency-Key':key}).status_code == 409
    with connect() as conn:
        conn.execute('UPDATE project_queue_limits SET max_pending=1')
    assert c.post(base+'/queue',json=p).status_code == 429
    assert c.put(base+f'/environments/{p["environment_id"]}/grants/{uid}',json={'actions':[]}).status_code == 200
    assert c.post(base+'/queue',json=p,headers={'Idempotency-Key':key}).status_code == 403
    assert queue.claim('AI',uuid4()) is None
    assert c.get(base+'/queue').json()['items'][0]['status'] == 'CANCELLED'


def test_pause_and_stale_revision_cancel(queue_project):
    _,c,_,base,p = queue_project
    add(c,base,p)
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=true')
    assert queue.claim('AI',uuid4()) is None
    assert c.get(base+'/queue').json()['items'][0]['status'] == 'QUEUED'
    r = c.post(base+f'/jobs/{p["job_id"]}/revisions',headers={'If-Match':'"1"'},json={'spec':{'changed':True}})
    assert r.status_code == 201
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=false')
    assert queue.claim('AI',uuid4()) is None
    assert c.get(base+'/queue').json()['items'][0]['status'] == 'CANCELLED'


def test_heartbeat_wrong_lease_and_atomic_completion(queue_project,monkeypatch):
    _,c,_,base,p = queue_project
    add(c,base,p)
    t = queue.claim('AI',uuid4())
    for wid,epoch,token in [(uuid4(),t['epoch'],t['lease_token']),(t['worker_id'],t['epoch']+1,t['lease_token']),(t['worker_id'],t['epoch'],'wrong')]:
        with pytest.raises(DomainError):
            queue.worker_update(t['id'],wid,epoch,token)
    queue.worker_update(t['id'],t['worker_id'],t['epoch'],t['lease_token'])
    original = queue.emit
    def fail(*args,**kwargs):
        raise RuntimeError('injected event failure')
    monkeypatch.setattr(queue,'emit',fail)
    with pytest.raises(RuntimeError):
        finish(t)
    with connect() as conn:
        assert not conn.execute('SELECT 1 FROM controlled_results').fetchone()
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(UUID(str(t['id'])),)).fetchone()['status'] == 'RUNNING'
    monkeypatch.setattr(queue,'emit',original)
    finish(t)
    with pytest.raises(DomainError):
        finish(t)


def test_process_restart_does_not_drop_or_replay_work(queue_project):
    _,c,_,base,p = queue_project
    first = add(c,base,p)
    second = add(c,base,p)
    command = [sys.executable,'-m','app.test_worker','--kind','AI']
    worker = subprocess.Popen(command+['--duration','300'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            with connect() as conn:
                row = conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(first,)).fetchone()
            if row['status']=='RUNNING':
                break
            assert worker.poll() is None
            time.sleep(0.05)
        assert row['status']=='RUNNING'
        worker.terminate()
        worker.communicate(timeout=5)
        assert worker.returncode != 0
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.communicate(timeout=5)
    # New worker process has no authority to reclaim a dead process's slot.
    restarted = subprocess.run(command+['--duration','0'],capture_output=True,text=True,timeout=10,check=False)
    assert restarted.returncode == 0, restarted.stderr
    assert 'no eligible' in restarted.stdout
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(second,)).fetchone()['status']=='QUEUED'
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(first,))
    restarted = subprocess.run(command+['--duration','0'],capture_output=True,text=True,timeout=10,check=False)
    assert restarted.returncode == 0
    assert 'no eligible' in restarted.stdout
    assert c.post(base+f'/queue/{first}/reconcile-test',json={'reason':'程序已終止，受控結果表核對後進行 fencing。'}).status_code == 200
    restarted = subprocess.run(command+['--duration','0'],capture_output=True,text=True,timeout=10,check=False)
    assert restarted.returncode == 0, restarted.stderr
    with connect() as conn:
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(first,)).fetchone()['status']=='FAILED'
        assert conn.execute('SELECT status FROM queue_tasks WHERE id=%s',(second,)).fetchone()['status']=='SUCCEEDED'
        assert conn.execute('SELECT count(*) n FROM controlled_results').fetchone()['n']==1
