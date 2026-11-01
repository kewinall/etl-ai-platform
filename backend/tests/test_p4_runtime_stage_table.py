import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location(
    'p4_runtime_stage_table', SCRIPTS / 'p4_runtime_stage_table.py')
assert spec and spec.loader
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)


def example():
    run_id, task_id = str(uuid4()), str(uuid4())
    hpl = b'<pipeline>fixed synthetic staging</pipeline>'
    manifest = {
        'run_id': run_id, 'staging_schema': stage.schema.STAGE,
        'staging_table': 'stg_' + run_id.replace('-', ''),
        'staging_columns': stage.EXPECTED_COLUMNS,
        'target_spec': {'connection_ref': 'aiserver_trial',
                        'schema_name': 'etl_ai_p4_synthetic',
                        'table_name': 'copied', 'mode': 'APPEND',
                        'error_policy': 'REJECT_BATCH',
                        'fields': [{'name': 'id', 'type': 'STRING'},
                                   {'name': 'amount', 'type': 'DECIMAL',
                                    'precision': 18, 'scale': 2}]},
        'staging_only': True, 'final_write_authorized': False,
        'bound_hpl_sha256': hashlib.sha256(hpl).hexdigest(),
    }
    manifest['target_digest'] = hashlib.sha256(json.dumps(
        manifest['target_spec'], sort_keys=True, separators=(',', ':'),
        ensure_ascii=False).encode()).hexdigest()
    manifest['manifest_digest'] = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False).encode()).hexdigest()
    scope = {'run_id': run_id, 'task_id': task_id, 'epoch': 1,
             'staging_schema': stage.schema.STAGE,
             'staging_table': manifest['staging_table'],
             'staging_manifest_digest': manifest['manifest_digest'],
             'bound_hpl_sha256': manifest['bound_hpl_sha256']}
    envelope = {'run_id': run_id, 'task_id': task_id,
                'epoch': 1, 'manifest': manifest}
    return scope, envelope, {'bound.hpl': hpl}


def test_stage_destination_rejects_schema_table_and_digest_tamper():
    scope, envelope, members = example()
    assert stage._destination(scope, envelope, members) == scope['staging_table']
    for changed in ({**scope, 'staging_schema': 'etl_ai_p4_trial'},
                    {**scope, 'staging_table': 'stg_' + uuid4().hex},
                    {**scope, 'staging_manifest_digest': '0' * 64},
                    {**scope, 'task_id': str(uuid4())}):
        with pytest.raises(RuntimeError, match='scope or bundle mismatch'):
            stage._destination(changed, envelope, members)
    with pytest.raises(RuntimeError, match='scope or bundle mismatch'):
        stage._destination(scope, envelope, {'bound.hpl': members['bound.hpl'] + b'x'})


def test_stage_provision_creates_once_and_checks_separate_roles(monkeypatch):
    scope, envelope, members = example()
    calls = []
    created = False

    def admin(sql, private_sql=False):
        nonlocal created
        calls.append((sql, private_sql))
        if sql.startswith('SELECT COUNT(*) FROM v_catalog.tables'):
            return '1' if created else '0'
        if sql.startswith('SELECT schema_owner'):
            return 'dbadmin'
        if sql.startswith('CREATE TABLE'):
            created = True
        if sql.startswith('SELECT column_name'):
            return 'c0001|varchar(4000)|t\nc0002|numeric(18,2)|t'
        if sql.startswith('SELECT owner_name'):
            return 'dbadmin'
        if sql.startswith('SELECT COUNT(*) FROM etl_ai_p4_stage'):
            return '0'
        return ''

    monkeypatch.setattr(stage, '_lab_gate', lambda: None)
    monkeypatch.setattr(stage.roles, 'admin', admin)
    monkeypatch.setattr(stage, '_grant_rows', lambda _table: (
        {stage.private.ROLES['runner']: {'SELECT', 'INSERT'},
         stage.private.ROLES['verifier']: {'SELECT'}} if created else {}))
    monkeypatch.setattr(stage.schema, 'access',
                        lambda role, sql, *, allowed: calls.append((role, sql, allowed)))
    pulses = []
    result = stage.provision(scope, envelope, members, lambda: pulses.append(True))
    assert result['external_result'] == 'UNKNOWN'
    assert result['privilege_checks'] == 6 and len(pulses) >= 6
    assert any(call[0].startswith('CREATE TABLE etl_ai_p4_stage.stg_')
               for call in calls if len(call) == 2)
    assert ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_stage.' +
            scope['staging_table'] + ';', False) in calls
    with pytest.raises(RuntimeError, match='already exists'):
        stage.provision(scope, envelope, members, lambda: None)


def test_stage_audit_requires_committed_matching_manifest(monkeypatch):
    scope, envelope, _ = example()
    row = {'run_id': scope['run_id'], 'manifest': envelope['manifest'],
           'manifest_digest': scope['staging_manifest_digest'],
           'plan_schema': stage.schema.STAGE}

    def database(rows):
        def run(args, **_kwargs):
            if args[:2] == ['docker', 'compose']:
                return SimpleNamespace(stdout='a' * 64)
            return SimpleNamespace(stdout=json.dumps(rows))
        monkeypatch.setattr(stage.schema.subprocess, 'run', run)

    database([row])
    assert stage.schema.expected_stage_tables() == {scope['staging_table']}
    database([{**row, 'plan_schema': 'etl_ai_p4_trial'}])
    with pytest.raises(RuntimeError, match='committed stage attempt invalid'):
        stage.schema.expected_stage_tables()
    database([{**row, 'manifest_digest': '0' * 64}])
    with pytest.raises(RuntimeError, match='committed stage attempt invalid'):
        stage.schema.expected_stage_tables()
    expected = stage.schema.expected_grants({scope['staging_table']})
    assert expected[(stage.private.ROLES['runner'], 'TABLE', stage.schema.STAGE,
                     scope['staging_table'])] == {'SELECT', 'INSERT'}
    assert expected[(stage.private.ROLES['verifier'], 'TABLE', stage.schema.STAGE,
                     scope['staging_table'])] == {'SELECT'}
    assert (stage.private.ROLES['fencer'], 'TABLE', stage.schema.STAGE,
            scope['staging_table']) not in expected


def test_stage_audit_rejects_unrecorded_physical_table(monkeypatch):
    static = {schema + '.' + table for schema, table in stage.schema.TABLE_DDL}
    orphan = 'stg_' + uuid4().hex
    monkeypatch.setattr(stage.schema, 'count', lambda _sql: 1)
    monkeypatch.setattr(stage.schema, 'catalog_tables',
                        lambda: static | {stage.schema.STAGE + '.' + orphan})
    with pytest.raises(RuntimeError, match='unexpected object'):
        stage.schema.ensure_tables(())
    with pytest.raises(RuntimeError, match='grant name invalid'):
        stage.schema.expected_grants({'stg_bad; DROP TABLE'})


def test_stage_grant_catalog_accepts_only_exact_owner_and_scoped_roles(monkeypatch):
    lines = ('dbadmin|INSERT*, SELECT*, UPDATE*, DELETE*, ALTER*, REFERENCES*, '
             'DROP*, TRUNCATE*\netl_ai_trial_runner|INSERT, SELECT\n'
             'etl_ai_trial_verifier|SELECT')
    monkeypatch.setattr(stage.roles, 'admin', lambda _sql: lines)
    table = 'stg_' + uuid4().hex
    assert stage._grant_rows(table) == {
        stage.private.ROLES['runner']: {'INSERT', 'SELECT'},
        stage.private.ROLES['verifier']: {'SELECT'}}
    monkeypatch.setattr(stage.roles, 'admin',
                        lambda _sql: lines.replace('DROP*', 'DROP'))
    with pytest.raises(RuntimeError, match='owner privilege mismatch'):
        stage._grant_rows(table)
