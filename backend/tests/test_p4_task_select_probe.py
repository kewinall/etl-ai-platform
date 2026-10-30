import importlib.util
import sys
from pathlib import Path
from uuid import uuid4

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p4_task_select_probe', SCRIPTS / 'p4_task_select_probe.py')
assert spec and spec.loader
bound = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bound)


def binding():
    return {'task_id': str(uuid4()), 'project_id': str(uuid4()),
            'environment_id': str(uuid4()), 'connection_id': str(uuid4()),
            'actor_id': str(uuid4()), 'epoch': 1}


def test_task_bound_select_checks_before_and_after_secret_read(monkeypatch):
    task = binding()
    checks = []
    monkeypatch.setattr(bound.gate, 'task_binding', lambda *_: task)
    def check(*_args):
        checks.append(True)
        return {**task, 'result': 'P4_TASK_BOUND_CHECK_PASS', 'write_authorized': False}
    monkeypatch.setattr(bound.gate, 'check_task', check)
    def select(roles, *, before_role):
        assert roles == ('runner',)
        before_role('runner')  # before reading the P0 role credential
        before_role('runner')  # after reading, before the fixed SELECT worker
        return {'runner': {'result': 'RUNNER_SELECT_PASS', 'credential_copy': False}}
    monkeypatch.setattr(bound.probe, 'run_roles', select)
    result = bound.run(task['task_id'], str(uuid4()), 1, 'x' * 40)
    assert len(checks) == 2
    assert result == {'result': 'P4_TASK_BOUND_SELECT_PASS', 'task_id': task['task_id'],
                      'epoch': 1, 'role': 'runner', 'credential_copy': False,
                      'write_authorized': False}


def test_task_bound_select_refuses_fenced_lease_and_revocation(monkeypatch):
    task = binding()
    started = []
    def select(_roles, *, before_role):
        started.append(True)
        before_role('runner')
        before_role('runner')
        return {'runner': {'result': 'RUNNER_SELECT_PASS', 'credential_copy': False}}
    monkeypatch.setattr(bound.probe, 'run_roles', select)
    monkeypatch.setattr(bound.gate, 'task_binding', lambda *_: (_ for _ in ()).throw(
        RuntimeError('P4 task lease not current')))
    with pytest.raises(RuntimeError, match='lease not current'):
        bound.run(task['task_id'], str(uuid4()), 1, 'x' * 40)
    assert started == []
    monkeypatch.setattr(bound.gate, 'task_binding', lambda *_: task)
    calls = []
    def check(*_args):
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError('connection not verified and active')
        return {**task, 'result': 'P4_TASK_BOUND_CHECK_PASS', 'write_authorized': False}
    monkeypatch.setattr(bound.gate, 'check_task', check)
    with pytest.raises(RuntimeError, match='not verified and active'):
        bound.run(task['task_id'], str(uuid4()), 1, 'x' * 40)
    assert len(calls) == 2
