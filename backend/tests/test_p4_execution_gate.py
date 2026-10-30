import importlib.util
import json
import os
import stat
import sys
from pathlib import Path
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
