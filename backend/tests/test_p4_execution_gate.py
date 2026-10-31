import hashlib
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p4_execution_gate', SCRIPTS / 'p4_execution_gate.py')
assert spec and spec.loader
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def fixture_row():
    return {'project_id': str(uuid4()), 'environment_id': str(uuid4()),
            'id': str(uuid4()), 'secret_id': str(uuid4()),
            'credential_state': 'ACTIVE', 'verified_at': '2026-10-30T00:00:00Z',
            'database_name': 'AIServer'}


def private_store(tmp_path, monkeypatch, row):
    parent = tmp_path / '.secrets'
    parent.mkdir(mode=0o700)
    store = parent / 'p4'
    store.mkdir(mode=0o700)
    monkeypatch.setattr(gate.credentials, 'STORE', store)
    for role in ('runner', 'verifier'):
        path = gate.credentials.secret_path(row, role)
        path.write_text(json.dumps({'username': gate.credentials.ROLES[role],
                                    'password': 'synthetic-only-' + role}))
        os.chmod(path, 0o600)
    return store


def test_prewrite_gate_requires_live_grant_active_reference_and_both_secrets(tmp_path, monkeypatch):
    row = fixture_row()
    store = private_store(tmp_path, monkeypatch, row)
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: row)
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    assert gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))['result'] == 'P4_CONNECTION_GATE_PASS'
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: False)
    with pytest.raises(RuntimeError, match='execute grant denied'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    row['credential_state'] = 'REVOKED'
    with pytest.raises(RuntimeError, match='not verified and active'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    row['credential_state'] = 'ACTIVE'
    row['verified_at'] = None
    with pytest.raises(RuntimeError, match='not verified and active'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    row['verified_at'] = '2026-10-30T00:00:00Z'
    (store / (row['secret_id'] + '.runner.json')).unlink()
    with pytest.raises(FileNotFoundError):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))


def test_prewrite_gate_rejects_destination_symlink_and_loose_file(tmp_path, monkeypatch):
    row = fixture_row()
    private_store(tmp_path, monkeypatch, row)
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: row)
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    row['database_name'] = 'other_db'
    with pytest.raises(RuntimeError, match='destination mismatch'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    row['database_name'] = 'AIServer'
    path = gate.credentials.secret_path(row, 'verifier')
    path.unlink()
    path.symlink_to(tmp_path / 'outside')
    with pytest.raises(RuntimeError, match='not private'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    path.unlink()
    path.write_text(json.dumps({'username': gate.credentials.ROLES['verifier'],
                                'password': 'synthetic'}))
    os.chmod(path, 0o644)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    with pytest.raises(RuntimeError, match='not private'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))
    os.chmod(path, 0o600)
    path.write_text('[]')
    with pytest.raises(RuntimeError, match='record invalid'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))


def test_p0_lab_source_uses_scoped_metadata_gate_without_copy(monkeypatch):
    row = fixture_row()
    row['credential_source'] = 'P0_LAB'
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: row)
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    calls = []
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: calls.append(True))
    assert gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))['result'] == 'P4_CONNECTION_GATE_PASS'
    assert calls == [True]
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: (_ for _ in ()).throw(
        RuntimeError('P0 trial lab is not running')))
    with pytest.raises(RuntimeError, match='not running'):
        gate.check(row['project_id'], row['environment_id'], row['id'], str(uuid4()))


def test_task_binding_derives_actor_and_requires_live_p4_lease(monkeypatch):
    task_id, worker_id = str(uuid4()), str(uuid4())
    row = {'task_id': task_id, 'run_id': str(uuid4()), 'project_id': str(uuid4()),
           'environment_id': str(uuid4()), 'connection_id': str(uuid4()),
           'actor_id': str(uuid4()), 'epoch': 3}
    expected_digest = hashlib.sha256(('x' * 40).encode()).hexdigest()
    statements = []

    def fake_run(args, **_kwargs):
        if args[:2] == ['docker', 'compose']:
            return SimpleNamespace(stdout='trial-db')
        assert args[:4] == ['docker', 'exec', 'trial-db', 'psql']
        statement = args[args.index('-c') + 1]
        statements.append(statement)
        return SimpleNamespace(stdout=json.dumps(row) if expected_digest in statement else '')

    monkeypatch.setattr(gate.subprocess, 'run', fake_run)
    assert gate.task_binding(task_id, worker_id, 3, 'x' * 40) == row
    statement = statements[0]
    for invariant in ("NOT q.paused", "t.kind='HOP'", "t.purpose='P4_EXECUTION'",
                      "x.state='ISSUED'", "x.expires_at>now()", "s.stage=4",
                      "r.id=t.run_id", "u.auth_version::text",
                      "t.status='RUNNING'", "t.connection_id IS NOT NULL",
                      "t.heartbeat_at>now()-interval '20 seconds'", expected_digest):
        assert invariant in statement
    with pytest.raises(RuntimeError, match='lease not current'):
        gate.task_binding(task_id, worker_id, 3, 'y' * 40)
    with pytest.raises(RuntimeError, match='invalid task epoch'):
        gate.task_binding(task_id, worker_id, 0, 'x' * 40)


def test_task_check_rejects_binding_change_during_gate(monkeypatch):
    binding = {'task_id': str(uuid4()), 'run_id': str(uuid4()), 'project_id': str(uuid4()),
               'environment_id': str(uuid4()), 'connection_id': str(uuid4()),
               'actor_id': str(uuid4()), 'epoch': 1}
    observed = []
    monkeypatch.setattr(gate, 'task_binding', lambda *_: binding)
    monkeypatch.setattr(gate, 'checked_connection', lambda *args: (
        observed.append(args) or {'result': 'P4_CONNECTION_GATE_PASS', 'write_authorized': False},
        ('stable',)))
    result = gate.check_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)
    assert result['result'] == 'P4_TASK_BOUND_CHECK_PASS'
    assert result['write_authorized'] is False
    assert observed == [(binding['project_id'], binding['environment_id'],
                         binding['connection_id'], binding['actor_id'],
                         'etl_ai_p4_trial')] * 2
    calls = iter((binding, {**binding, 'actor_id': str(uuid4())}))
    monkeypatch.setattr(gate, 'task_binding', lambda *_: next(calls))
    with pytest.raises(RuntimeError, match='changed during check'):
        gate.check_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)


def test_task_check_refuses_connection_revoke_during_prewrite(monkeypatch):
    binding = {'task_id': str(uuid4()), 'run_id': str(uuid4()), 'project_id': str(uuid4()),
               'environment_id': str(uuid4()), 'connection_id': str(uuid4()),
               'actor_id': str(uuid4()), 'epoch': 1}
    active = fixture_row()
    active.update({'project_id': binding['project_id'], 'environment_id': binding['environment_id'],
                   'id': binding['connection_id'], 'credential_source': 'P0_LAB', 'version': 2})
    revoked = {**active, 'credential_state': 'REVOKED', 'verified_at': None, 'version': 3}
    rows = iter((active, revoked))
    monkeypatch.setattr(gate, 'task_binding', lambda *_: binding)
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: next(rows))
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: None)
    with pytest.raises(RuntimeError, match='not verified and active'):
        gate.check_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)


def test_task_check_refuses_permission_or_version_change_during_prewrite(monkeypatch):
    binding = {'task_id': str(uuid4()), 'run_id': str(uuid4()), 'project_id': str(uuid4()),
               'environment_id': str(uuid4()), 'connection_id': str(uuid4()),
               'actor_id': str(uuid4()), 'epoch': 1}
    row = fixture_row()
    row.update({'project_id': binding['project_id'], 'environment_id': binding['environment_id'],
                'id': binding['connection_id'], 'credential_source': 'P0_LAB', 'version': 2})
    monkeypatch.setattr(gate, 'task_binding', lambda *_: binding)
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: row)
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: None)
    grants = iter((True, False))
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: next(grants))
    with pytest.raises(RuntimeError, match='execute grant denied'):
        gate.check_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)
    versions = iter((row, {**row, 'version': 3}))
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: next(versions))
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    with pytest.raises(RuntimeError, match='connection changed during check'):
        gate.check_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)


def test_runtime_stage_gate_reads_only_dedicated_roles(monkeypatch):
    row = fixture_row()
    row['credential_source'] = 'P0_LAB'
    monkeypatch.setattr(gate.credentials, 'lookup', lambda *_: row)
    monkeypatch.setattr(gate, 'execute_grant', lambda *_: True)
    monkeypatch.setattr(gate, 'p0_lab_credentials_present', lambda: pytest.fail('P0 read'))
    calls = []
    monkeypatch.setattr(gate.runtime_secrets, 'read', lambda role: calls.append(role))
    gate.checked_connection(row['project_id'], row['environment_id'], row['id'],
                            str(uuid4()), 'etl_ai_p4_stage')
    assert calls == ['runner', 'verifier', 'fencer']
    row['credential_source'] = 'STAGED_HOST'
    monkeypatch.setattr(gate, 'credential_present', lambda *_: pytest.fail('P0 host read'))
    gate.checked_connection(row['project_id'], row['environment_id'], row['id'],
                            str(uuid4()), 'etl_ai_p4_stage')
    assert calls == ['runner', 'verifier', 'fencer'] * 2
    monkeypatch.setattr(gate.runtime_secrets, 'read', lambda role: (
        (_ for _ in ()).throw(RuntimeError('dedicated role missing'))
        if role == 'verifier' else b'present'))
    with pytest.raises(RuntimeError, match='dedicated role missing'):
        gate.checked_connection(row['project_id'], row['environment_id'], row['id'],
                                str(uuid4()), 'etl_ai_p4_stage')


def test_started_gate_rejects_stage_mode_mismatch(monkeypatch):
    binding = {'task_id': str(uuid4()), 'run_id': str(uuid4()),
               'project_id': str(uuid4()), 'environment_id': str(uuid4()),
               'connection_id': str(uuid4()), 'actor_id': str(uuid4()),
               'epoch': 1, 'staging_schema': 'etl_ai_p4_stage',
               'staging_manifest_digest': 'a' * 64, 'bound_hpl_sha256': 'b' * 64}
    monkeypatch.setattr(gate, 'task_binding', lambda *_args, **_kwargs: binding)
    monkeypatch.delenv('ETL_AI_P4_RUNTIME_STAGE', raising=False)
    with pytest.raises(RuntimeError, match='stage mode changed'):
        gate.check_started_task(binding['task_id'], str(uuid4()), 1, 'x' * 40)
