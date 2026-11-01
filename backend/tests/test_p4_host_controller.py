import hashlib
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

    def record(self, task, evidence):
        self.calls.append('record')
        fingerprint = hashlib.sha256(json.dumps(
            evidence, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode()).hexdigest()
        return {'status': 'STAGING_VERIFIED', 'run_id': task['run_id'],
                'task_id': task['id'], 'epoch': task['epoch'],
                'evidence_digest': fingerprint, 'external_result': 'UNKNOWN',
                'final_write': False}

    def reserve(self, task):
        self.calls.append('reserve')
        contract = {'profile': 'P4_RUN_SYNTHETIC_V1', 'run_id': task['run_id']}
        fingerprint = hashlib.sha256(json.dumps(
            contract, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode()).hexdigest()
        return {'status': 'PUBLICATION_ATTEMPT_RESERVED',
                'run_id': task['run_id'], 'task_id': task['id'],
                'epoch': task['epoch'], 'intent_id': self.intent_id,
                'contract_digest': fingerprint, 'contract': contract,
                'external_result': 'UNKNOWN',
                'final_write': False, 'automatic_replay': False}

    def finalize(self, task, evidence):
        self.calls.append('finalize')
        fingerprint = hashlib.sha256(json.dumps(
            evidence, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode()).hexdigest()
        return {'status': 'FINAL_VERIFIED', 'run_id': task['run_id'],
                'task_id': task['id'], 'epoch': task['epoch'],
                'evidence_digest': fingerprint, 'external_result': 'UNKNOWN',
                'automatic_replay': False}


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
                'bound_hpl_sha256': 'b' * 64,
                'staging_schema': 'etl_ai_p4_trial'}


def archive(monkeypatch, bridge):
    monkeypatch.setattr(host, 'read_archive', lambda raw, **scope: (
        {'intent_id': bridge.intent_id,
         'manifest': {'staging_table': 'stg_' + uuid4().hex}},
        {'bundle.json': b'fixed'}))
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
                'independent_verification': 'PASS',
                'evidence': {'profile': 'synthetic-only'}}

    result = host.run_one(bridge, gate, lambda *_: called.append('provision'),
                          stage, interval=0.01)
    assert result == {'claimed': True, 'run_id': task['run_id'],
                      'staging_attempt': 'COMPLETED', 'external_result': 'UNKNOWN',
                      'publication_attempt': 'RESERVED',
                      'publication_contract_digest': result['publication_contract_digest'],
                      'independent_verification': 'PASS', 'automatic_replay': False,
                      'evidence_digest': result['evidence_digest'],
                      'heartbeat_count': result['heartbeat_count']}
    assert result['heartbeat_count'] >= 1
    assert gate.calls == ['issued', 'started', 'started', 'started']
    assert bridge.calls.index('begin') < bridge.calls.index('prepare')
    assert bridge.calls.index('record') < bridge.calls.index('reserve')
    assert called[0] == 'provision'
    assert called[1][0]['staging_manifest_digest'] == 'a' * 64
    assert called[1][0]['staging_schema'] == 'etl_ai_p4_trial'
    assert called[1][1]['intent_id'] == bridge.intent_id


def test_stage_only_records_independent_receipt_without_publication(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)

    def stage(_scope, _envelope, _members, pulse):
        pulse()
        return {'run_id': task['run_id'], 'task_id': task['id'],
                'epoch': task['epoch'], 'final_write': False,
                'independent_verification': 'PASS',
                'evidence': {'profile': 'bounded-customer'}}

    with pytest.raises(ValueError):
        host.run_one(bridge, gate, lambda *_: None, stage,
                     stage_only=True, publish=lambda *_: None)
    assert bridge.calls == []
    result = host.run_one(bridge, gate, lambda *_: None, stage,
                          stage_only=True)
    assert result['staging_attempt'] == 'COMPLETED'
    assert result['publication_attempt'] == 'NOT_RESERVED'
    assert result['external_result'] == 'UNKNOWN'
    assert result['independent_verification'] == 'PASS'
    assert result['automatic_replay'] is False
    assert 'reserve' not in bridge.calls and 'finalize' not in bridge.calls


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


def test_host_rejects_unbound_verifier_ack(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    original = bridge.record

    def wrong_ack(claimed, evidence):
        return {**original(claimed, evidence), 'evidence_digest': '0' * 64}

    bridge.record = wrong_ack

    def stage(scope, *_args):
        return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                'epoch': scope['epoch'], 'final_write': False,
                'independent_verification': 'PASS', 'evidence': {'synthetic': 'safe'}}

    with pytest.raises(RuntimeError, match='receipt mismatch'):
        host.run_one(bridge, gate, lambda *_: None, stage)
    assert bridge.calls[-1] == 'record'


def test_host_never_reserves_if_binding_changes_after_receipt(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    original = gate.check_started_task
    calls = [0]

    def changed(*args):
        calls[0] += 1
        row = original(*args)
        return row if calls[0] < 3 else {**row, 'bound_hpl_sha256': 'c' * 64}

    gate.check_started_task = changed

    def stage(scope, *_args):
        return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                'epoch': scope['epoch'], 'final_write': False,
                'independent_verification': 'PASS',
                'evidence': {'synthetic': 'safe'}}

    with pytest.raises(RuntimeError, match='binding changed before reservation'):
        host.run_one(bridge, gate, lambda *_: None, stage)
    assert bridge.calls[-1] == 'record'


def test_host_rejects_unbound_reservation_reply(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    original = bridge.reserve

    def wrong_ack(claimed):
        return {**original(claimed), 'contract_digest': 'broken'}

    bridge.reserve = wrong_ack

    def stage(scope, *_args):
        return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                'epoch': scope['epoch'], 'final_write': False,
                'independent_verification': 'PASS',
                'evidence': {'synthetic': 'safe'}}

    with pytest.raises(RuntimeError, match='reservation mismatch'):
        host.run_one(bridge, gate, lambda *_: None, stage)
    assert bridge.calls[-1] == 'reserve'


def test_host_invokes_explicit_publisher_once_after_last_gate(monkeypatch):
    task = claim()
    bridge, gate = Bridge(task), Gate(task)
    archive(monkeypatch, bridge)
    seen = []

    def stage(scope, *_args):
        return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                'epoch': scope['epoch'], 'final_write': False,
                'independent_verification': 'PASS',
                'evidence': {'synthetic': 'safe'}}

    def publish(scope, reservation, pulse):
        pulse()
        seen.append((scope.copy(), reservation.copy(), len(gate.calls)))
        return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                'epoch': scope['epoch'],
                'contract_digest': reservation['contract_digest'],
                'independent_final_verification': 'PASS',
                'external_result': 'UNKNOWN',
                'evidence': {'synthetic': 'safe'}}

    result = host.run_one(bridge, gate, lambda *_: None, stage,
                          publish=publish)
    assert result['independent_final_verification'] == 'PASS'
    assert result['external_result'] == 'UNKNOWN'
    assert len(seen) == 1 and seen[0][2] == 5
    assert bridge.calls[-2:] == ['reserve', 'finalize']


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
    bridge.record(task, {'synthetic': 'safe'})
    verify_command, verify_arguments = calls[-1]
    assert 'verify' in verify_command
    assert task['lease_token'] not in ' '.join(verify_command)
    assert verify_arguments['input'] == (
        task['lease_token'] + '\n' + '{"synthetic":"safe"}' + '\n').encode()
    def wrong_container(command, **_kwargs):
        if command[:2] == ['docker', 'compose']:
            return SimpleNamespace(returncode=0, stdout='a' * 64)
        return SimpleNamespace(returncode=0, stdout='running|other|api')

    monkeypatch.setattr(host.subprocess, 'run', wrong_container)
    with pytest.raises(RuntimeError, match='outside trial scope'):
        host.DockerBridge()
