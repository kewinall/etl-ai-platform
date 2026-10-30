import importlib.util
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p4_issue_proof', SCRIPTS / 'p4_issue_proof.py')
assert spec and spec.loader
issuer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(issuer)


def item():
    return {'project_id': str(uuid4()), 'environment_id': str(uuid4()),
            'id': str(uuid4()), 'secret_id': str(uuid4()), 'version': 1,
            'credential_state': 'UNPROVISIONED', 'credential_source': 'STAGED_HOST',
            'database_name': 'AIServer', 'endpoint_host': 'vertica-lab',
            'endpoint_port': 5433}


def test_proof_issued_only_after_both_fixed_role_probes_and_scoped_recheck(monkeypatch):
    row = item()
    calls = []
    monkeypatch.setattr(issuer.credentials, 'lookup', lambda *_: dict(row))

    def role_probe(roles):
        calls.extend(roles)
        return {role: {'result': role.upper() + '_SELECT_PASS',
                       'role': issuer.credentials.ROLES[role], 'image': issuer.probe.IMAGE}
                for role in roles}

    def fake_run(args, **_):
        calls.append(args)
        if 'ps' in args:
            return subprocess.CompletedProcess(args, 0, stdout='synthetic-db')
        query = args[-1]
        assert all(row[key] in query for key in ('project_id', 'environment_id',
                                                 'id', 'secret_id'))
        assert "credential_state='UNPROVISIONED'" in query
        assert 'password' not in query.lower()
        proof_id = query.split("SELECT '")[1].split("'")[0]
        return subprocess.CompletedProcess(args, 0,
                                           stdout=proof_id + '\nINSERT 0 1\n')

    monkeypatch.setattr(issuer.probe, 'run_roles', role_probe)
    monkeypatch.setattr(issuer.subprocess, 'run', fake_run)
    result = issuer.issue(row['project_id'], row['environment_id'], row['id'])
    assert result['result'] == 'P4_TWO_ROLE_PROOF_ISSUED'
    assert calls[:2] == ['verifier', 'runner']


def test_proof_refuses_stale_or_failed_role_without_database_insert(monkeypatch):
    row = item()
    observed = []

    def changed_lookup(*_):
        observed.append('lookup')
        return {**row, 'version': 2} if len(observed) > 1 else dict(row)

    monkeypatch.setattr(issuer.credentials, 'lookup', changed_lookup)
    monkeypatch.setattr(issuer.probe, 'run_roles', lambda roles: {
        role: {'result': role.upper() + '_SELECT_PASS',
               'role': issuer.credentials.ROLES[role], 'image': issuer.probe.IMAGE}
        for role in roles})
    monkeypatch.setattr(issuer.subprocess, 'run', lambda *_args, **_kwargs: pytest.fail(
        'stale proof must not reach database insert'))
    with pytest.raises(RuntimeError, match='changed during proof'):
        issuer.issue(row['project_id'], row['environment_id'], row['id'])
    monkeypatch.setattr(issuer.credentials, 'lookup', lambda *_: dict(row))
    monkeypatch.setattr(issuer.probe, 'run_roles', lambda roles: {
        role: {'result': 'FAILED'} for role in roles})
    with pytest.raises(RuntimeError, match='role probe did not pass'):
        issuer.issue(row['project_id'], row['environment_id'], row['id'])
