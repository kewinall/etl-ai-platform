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


@pytest.mark.parametrize('fail_second', [False, True])
def test_two_roles_share_one_lab_session_and_cleanup(monkeypatch, fail_second):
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
            return SimpleNamespace(returncode=1 if role == 'runner' and fail_second else 0,
                                   stdout=(b'' if role == 'runner' and fail_second else
                                           (role.upper() + '_SELECT_PASS').encode()),
                                   stderr=b'Authentication failed' if role == 'runner' and fail_second else b'')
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
    if fail_second:
        with pytest.raises(RuntimeError, match='isolated runner SELECT failed'):
            probe.run_roles(('verifier', 'runner'))
    else:
        results = probe.run_roles(('verifier', 'runner'))
        assert [results[role]['result'] for role in ('verifier', 'runner')] == [
            'VERIFIER_SELECT_PASS', 'RUNNER_SELECT_PASS']
        assert all(not item['credential_copy'] for item in results.values())
    assert sum(args[:2] == ['docker', 'start'] for args in calls) == 1
    assert sum(args[:2] == ['docker', 'run'] for args in calls) == 2
    assert state == {'running': False, 'memory': 8 * 1024**3, 'swap': 16 * 1024**3}
