import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p4_host_controller',
                                              SCRIPTS / 'p4_host_controller.py')
assert spec and spec.loader
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def claim():
    return {'claimed': True, 'id': str(uuid4()), 'run_id': str(uuid4()),
            'worker_id': str(uuid4()), 'epoch': 1, 'lease_token': 'x' * 44,
            'purpose': 'P4_EXECUTION', 'kind': 'HOP', 'status': 'RUNNING'}


class Bridge:
    def __init__(self, task):
        self.task = task
        self.calls = []
        self.fail_heartbeat = False

    def claim(self):
        self.calls.append('claim')
        return self.task

    def heartbeat(self, task):
        self.calls.append('heartbeat')
        if self.fail_heartbeat:
            raise RuntimeError('fenced')
        return {'heartbeat': 'accepted', 'task_id': task['id'],
                'epoch': task['epoch']}

    def begin(self, task):
        self.calls.append('begin')
        return {'intent_id': str(uuid4()), 'run_id': task['run_id'],
                'task_id': task['id'], 'epoch': task['epoch'],
                'grant_consumed': True, 'external_result': 'UNKNOWN',
                'write_authorized': False}

    def prepare(self, _task):
        self.calls.append('prepare')
        return b'fixed-archive'


class Gate:
    def __init__(self, task):
        self.task = task
        self.calls = []
        self.deny = False

    def check_task(self, *_):
        self.calls.append('issued')
        if self.deny:
            raise RuntimeError('revoked')
        return {'result': 'P4_TASK_BOUND_CHECK_PASS',
                'task_id': self.task['id'], 'run_id': self.task['run_id'],
                'epoch': self.task['epoch'], 'write_authorized': False}

    def check_started_task(self, *_):
        self.calls.append('started')
        return {'result': 'P4_STAGING_BOUND_CHECK_PASS',
                'task_id': self.task['id'], 'run_id': self.task['run_id'],
                'epoch': self.task['epoch'], 'write_authorized': False,
                'staging_manifest_digest': 'a' * 64,
                'bound_hpl_sha256': 'b' * 64}


def archive(monkeypatch, bridge):
    monkeypatch.setattr(host, 'read_archive', lambda raw, **scope: (
        {'intent_id': bridge.intent_id}, {'bundle.json': b'fixed'}))
    original = bridge.begin

    def begin(task):
        result = original(task)
        bridge.intent_id = result['intent_id']
        return result
    bridge.begin = begin


def test_host_orders_claim_gates_grant_bundle_and_stage(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    called = []

    def stage(scope, envelope, members, pulse):
        pulse()
        called.append((scope, envelope, members))
        time.sleep(0.04)
        pulse()
        return {'run_id': task['run_id'], 'task_id': task['id'],
                'epoch': 1, 'final_write': False,
                'independent_verification': 'PASS'}

    result = host.run_one(bridge, gate, lambda *_: called.append('provision'),
                          stage, interval=0.01)
    assert result == {'claimed': True, 'run_id': task['run_id'],
                      'staging_attempt': 'COMPLETED', 'external_result': 'UNKNOWN',
                      'independent_verification': 'PASS', 'automatic_replay': False,
                      'heartbeat_count': result['heartbeat_count']}
    assert result['heartbeat_count'] >= 1
    assert gate.calls == ['issued', 'started', 'started']
    assert bridge.calls.index('begin') < bridge.calls.index('prepare')
    assert called[0] == 'provision'
    assert called[1][0]['staging_manifest_digest'] == 'a' * 64
    assert called[1][1]['intent_id'] == bridge.intent_id


def test_host_does_not_consume_grant_after_revocation(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    gate.deny = True
    with pytest.raises(RuntimeError, match='revoked'):
        host.run_one(bridge, gate, lambda *_: pytest.fail('provision ran'),
                     lambda *_: pytest.fail('stage ran'))
    assert bridge.calls == ['claim']


def test_host_keeps_unknown_when_bundle_or_heartbeat_fails(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    monkeypatch.setattr(host, 'read_archive', lambda *_args, **_kwargs: (
        _ for _ in ()).throw(ValueError('bundle mismatch')))
    with pytest.raises(ValueError, match='bundle mismatch'):
        host.run_one(bridge, gate, lambda *_: pytest.fail('provision ran'),
                     lambda *_: pytest.fail('stage ran'))
    assert bridge.calls.count('begin') == 1
    assert bridge.calls.count('prepare') == 1
    archive(monkeypatch, bridge)

    def stage(_scope, _envelope, _members, pulse):
        bridge.fail_heartbeat = True
        time.sleep(0.04)
        pulse()
        pytest.fail('fenced stage continued')

    with pytest.raises(RuntimeError, match='heartbeat lost'):
        host.run_one(bridge, gate, lambda *_: None, stage, interval=0.01)
    assert bridge.calls.count('begin') == 2


def test_host_rechecks_started_binding_after_provision(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    original = gate.check_started_task
    calls = [0]

    def changed(*args):
        calls[0] += 1
        row = original(*args)
        return row if calls[0] == 1 else {**row, 'bound_hpl_sha256': 'c' * 64}

    gate.check_started_task = changed
    with pytest.raises(RuntimeError, match='binding changed before Hop'):
        host.run_one(bridge, gate, lambda *_: None,
                     lambda *_: pytest.fail('Hop stage ran'))
    assert calls == [2]
    assert bridge.calls.count('begin') == 1


def test_host_idle_and_claim_shape_never_stage():
    bridge, gate = Bridge({'claimed': False}), Gate(claim())
    assert host.run_one(bridge, gate, lambda *_: pytest.fail('provision ran'),
                        lambda *_: pytest.fail('stage ran')) == {
        'claimed': False}
    task = claim()
    task['purpose'] = 'CONTROLLED_TEST'
    bridge = Bridge(task)
    with pytest.raises(RuntimeError, match='claim shape invalid'):
        host.run_one(bridge, gate, lambda *_: pytest.fail('provision ran'),
                     lambda *_: pytest.fail('stage ran'))
    assert bridge.calls == ['claim']


def test_docker_bridge_uses_stdin_for_lease_and_hides_failure(monkeypatch):
    task = claim()
    calls = []

    def invoke(command, **kwargs):
        calls.append((command, kwargs))
        if command[:2] == ['docker', 'compose']:
            return SimpleNamespace(returncode=0, stdout='a' * 64)
        if command[:2] == ['docker', 'inspect']:
            return SimpleNamespace(returncode=0, stdout='running|etl-ai-trial|api')
        if command[-1] == 'claim':
            return SimpleNamespace(returncode=0, stdout=json.dumps(task).encode())
        if 'begin' in command:
            return SimpleNamespace(returncode=1, stdout=b'', stderr=b'secret')
        return SimpleNamespace(returncode=0, stdout=b'{"heartbeat":"accepted"}')

    monkeypatch.setattr(host.subprocess, 'run', invoke)
    bridge = host.DockerBridge()
    assert bridge.claim() == task
    with pytest.raises(RuntimeError, match='needs reconciliation') as error:
        bridge.begin(task)
    assert 'secret' not in str(error.value)
    command, arguments = calls[-1]
    assert task['lease_token'] not in ' '.join(command)
    assert arguments['input'] == (task['lease_token'] + '\n').encode()
    def wrong_container(command, **_kwargs):
        if command[:2] == ['docker', 'compose']:
            return SimpleNamespace(returncode=0, stdout='a' * 64)
        return SimpleNamespace(returncode=0, stdout='running|other|api')

    monkeypatch.setattr(host.subprocess, 'run', wrong_container)
    with pytest.raises(RuntimeError, match='outside trial scope'):
        host.DockerBridge()
