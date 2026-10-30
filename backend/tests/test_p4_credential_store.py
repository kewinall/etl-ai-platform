import importlib.util
import json
import os
import stat
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

spec = importlib.util.spec_from_file_location(
    'p4_credentials', Path(__file__).resolve().parents[2] / 'scripts' / 'p4_credentials.py')
assert spec and spec.loader
credentials = importlib.util.module_from_spec(spec)
spec.loader.exec_module(credentials)


def row(state='UNPROVISIONED'):
    return {'secret_id': str(uuid4()), 'credential_state': state}


def test_staged_roles_are_private_distinct_and_never_activate_catalog(tmp_path, monkeypatch):
    root = tmp_path / '.secrets'
    root.mkdir(mode=0o700)
    monkeypatch.setattr(credentials, 'STORE', root / 'p4')
    item = row()
    marker = 'SYNTHETIC_PASSWORD_UNIQUE_TO_TEST'
    runner = credentials.stage(item, 'runner', marker)
    verifier = credentials.stage(item, 'verifier', marker + '2')
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(credentials.STORE.stat().st_mode) == 0o700
    assert stat.S_IMODE(runner.stat().st_mode) == 0o600
    assert stat.S_IMODE(verifier.stat().st_mode) == 0o600
    assert runner.read_bytes() != verifier.read_bytes()
    assert marker in runner.read_text() and marker + '2' in verifier.read_text()
    assert item['credential_state'] == 'UNPROVISIONED'
    with pytest.raises(FileExistsError):
        credentials.stage(item, 'runner', marker)
    with pytest.raises(RuntimeError, match='revoke the catalog'):
        credentials.remove_revoked(item)
    item['credential_state'] = 'REVOKED'
    assert credentials.remove_revoked(item) == 2
    assert credentials.remove_revoked(item) == 0
    assert list(credentials.STORE.iterdir()) == []


def test_credential_store_rejects_symlinks_bad_modes_and_active_reference(tmp_path, monkeypatch):
    root = tmp_path / '.secrets'
    root.mkdir(mode=0o700)
    store = root / 'p4'
    monkeypatch.setattr(credentials, 'STORE', store)
    item = row()
    assert credentials.identity(item['secret_id']) == item['secret_id']
    with pytest.raises(ValueError):
        credentials.identity('../../escape')
    with pytest.raises(RuntimeError, match='only unprovisioned'):
        credentials.stage(row('ACTIVE'), 'runner', 'synthetic')
    store.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(RuntimeError, match='directory ownership or mode'):
        credentials.stage(item, 'runner', 'synthetic')
    store.unlink()
    os.chmod(root, 0o755)
    with pytest.raises(RuntimeError, match='directory ownership or mode'):
        credentials.stage(item, 'runner', 'synthetic')


def test_lookup_requires_exact_project_environment_and_fixed_trial_endpoint(monkeypatch):
    project_id, environment_id, connection_id = (str(uuid4()) for _ in range(3))
    item = {'project_id': project_id, 'environment_id': environment_id,
            'id': connection_id, 'secret_id': str(uuid4()),
            'credential_state': 'UNPROVISIONED', 'engine': 'VERTICA',
            'endpoint_host': 'vertica-lab', 'endpoint_port': 5433,
            'database_name': 'docker', 'mode': 'TRIAL'}
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        value = 'synthetic-db-container' if len(calls) % 2 else json.dumps(item)
        return subprocess.CompletedProcess(args, 0, stdout=value)

    monkeypatch.setattr(credentials.subprocess, 'run', fake_run)
    assert credentials.lookup(project_id, environment_id, connection_id)['secret_id'] == item['secret_id']
    assert all('password' not in ' '.join(command).lower() for command in calls)
    item['mode'] = 'PRODUCTION'
    with pytest.raises(RuntimeError, match='fixed trial destination'):
        credentials.lookup(project_id, environment_id, connection_id)
    item['mode'] = 'TRIAL'
    item['endpoint_host'] = 'outside.example'
    with pytest.raises(RuntimeError, match='fixed trial destination'):
        credentials.lookup(project_id, environment_id, connection_id)
    item['endpoint_host'] = 'vertica-lab'
    item['project_id'] = str(uuid4())
    with pytest.raises(RuntimeError, match='scope mismatch'):
        credentials.lookup(project_id, environment_id, connection_id)
