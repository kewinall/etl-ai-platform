import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p4_verifier_probe', SCRIPTS / 'p4_verifier_probe.py')
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


@pytest.mark.parametrize('failure', [None, 'runner', 'guard'])
def test_two_roles_share_one_lab_session_and_cleanup(monkeypatch, failure):
    calls = []
    state = {'running': False, 'memory': 8 * 1024**3, 'swap': 16 * 1024**3}

    def inspect():
        return {'State': {'Running': state['running'], 'Health': {'Status': 'healthy'}},
                'HostConfig': {'Memory': state['memory'], 'MemorySwap': state['swap']}}

    def command(args, **_kwargs):
        calls.append(args)
        if args[:2] == ['docker', 'update']:
            state['memory'], state['swap'] = 6 * 1024**3, 6 * 1024**3
        elif args[:2] == ['docker', 'start']:
            state['running'] = True
        elif args[:2] == ['docker', 'exec']:
            return SimpleNamespace(stdout=b'synthetic-only')
        return SimpleNamespace(stdout=b'')

    def run(args, **kwargs):
        calls.append(args)
        if args[:2] == ['docker', 'run']:
            assert kwargs['input'] == b'synthetic-only\n'
            role = 'runner' if any('P4RunnerProbe.java' in str(arg) for arg in args) else 'verifier'
            return SimpleNamespace(returncode=1 if role == 'runner' and failure == 'runner' else 0,
                                   stdout=(b'' if role == 'runner' and failure == 'runner' else
                                           (role.upper() + '_SELECT_PASS').encode()),
                                   stderr=b'Authentication failed' if role == 'runner' and failure == 'runner' else b'')
        if args[:2] == ['docker', 'stop'] and args[-1] == probe.LAB:
            state['running'] = False
        if args[:2] == ['docker', 'update']:
            state['memory'], state['swap'] = 8 * 1024**3, 16 * 1024**3
        if args[:2] == ['docker', 'network'] and args[2] == 'inspect':
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)

    class InertWatcher:
        def __init__(self, **_kwargs):
            pass
        def start(self):
            pass
        def join(self, **_kwargs):
            pass

    monkeypatch.setattr(probe, 'inspect', inspect)
    monkeypatch.setattr(probe, 'command', command)
    monkeypatch.setattr(probe, 'memory_kib', lambda: 8 * 1024**2)
    monkeypatch.setattr(probe.shutil, 'disk_usage', lambda _path: SimpleNamespace(free=100 * 1024**3))
    monkeypatch.setattr(probe.threading, 'Thread', InertWatcher)
    monkeypatch.setattr(probe.subprocess, 'run', run)
    guard_calls = []
    def guard(role):
        guard_calls.append(role)
        if failure == 'guard' and role == 'runner' and guard_calls.count('runner') == 2:
            raise RuntimeError('task revoked before credential delivery')
    if failure:
        message = ('task revoked' if failure == 'guard' else 'isolated runner SELECT failed')
        with pytest.raises(RuntimeError, match=message):
            probe.run_roles(('verifier', 'runner'), before_role=guard)
    else:
        results = probe.run_roles(('verifier', 'runner'), before_role=guard)
        assert [results[role]['result'] for role in ('verifier', 'runner')] == [
            'VERIFIER_SELECT_PASS', 'RUNNER_SELECT_PASS']
        assert all(not item['credential_copy'] for item in results.values())
        assert guard_calls == ['verifier', 'verifier', 'runner', 'runner']
    assert sum(args[:2] == ['docker', 'start'] for args in calls) == 1
    assert sum(args[:2] == ['docker', 'run'] for args in calls) == (1 if failure == 'guard' else 2)
    assert state == {'running': False, 'memory': 8 * 1024**3, 'swap': 16 * 1024**3}


def test_changed_probe_source_rejected_before_lab_start(monkeypatch):
    monkeypatch.setitem(probe.ROLE_SOURCE_DIGESTS, 'runner', '0' * 64)
    with pytest.raises(RuntimeError, match='fixed probe source changed'):
        probe.run_roles(('runner',))
