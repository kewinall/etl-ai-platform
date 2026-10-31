"""One Run, one consumed grant, one immutable external staging attempt."""
import json
import os
import tarfile
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import p4_bound_bundle as guard
import psycopg
import pytest
from app import p3_candidates, p4_staging_attempt, p4_worker_bridge, p4_write_intent
from app.contracts import DomainError, digest
from app.db import connect
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA
from test_auth import admin, auth_env
from test_p4_activation import gate
from test_p4_write_intent import claimed_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def consumed(review_project, tmp_path, admin, monkeypatch):
    owner, operator, base, run, task = claimed_run(review_project, tmp_path,
                                                    admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_WRITE_INTENT', 'enabled')
    intent = p4_write_intent.begin_write(task['id'], task['worker_id'],
                                         task['epoch'], task['lease_token'])
    return owner, operator, base, run, task, intent


def invoke(task):
    return p4_staging_attempt.prepare_once(task['id'], task['worker_id'],
                                           task['epoch'], task['lease_token'])


def test_attempt_seals_run_source_and_hpl_once(review_project, tmp_path,
                                              admin, monkeypatch):
    _, _, _, run, task, intent = consumed(review_project, tmp_path,
                                          admin, monkeypatch)
    with pytest.raises(DomainError) as disabled:
        invoke(task)
    assert disabled.value.code == 'CAPABILITY_NOT_READY'
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    bundle = invoke(task)
    manifest = bundle['manifest']
    assert bundle['run_id'] == run['id'] and bundle['intent_id'] == intent['intent_id']
    assert manifest['run_id'] == run['id'] and manifest['staging_only'] is True
    assert manifest['final_write_authorized'] is False
    assert sha256(bundle['hpl']).hexdigest() == manifest['bound_hpl_sha256']
    assert digest({key: value for key, value in manifest.items()
                   if key != 'manifest_digest'}) == manifest['manifest_digest']
    assert bundle['sources'] and all(bundle['sources'].values())
    with connect() as conn:
        attempt = conn.execute('''SELECT * FROM execution_staging_attempts
            WHERE run_id=%s''', (run['id'],)).fetchone()
        assert str(attempt['intent_id']) == intent['intent_id']
        assert attempt['staging_manifest'] == manifest
        assert attempt['bound_hpl_sha256'] == manifest['bound_hpl_sha256']
        assert conn.execute("SELECT count(*) n FROM audit_events WHERE kind='p4_staging_attempt_started'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM outbox o JOIN audit_events a ON a.id=o.event_id WHERE a.kind='p4_staging_attempt_started'").fetchone()['n'] == 1
    with pytest.raises(DomainError) as replay:
        invoke(task)
    assert replay.value.code == 'P4_STAGING_ATTEMPT_EXISTS'
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute('DELETE FROM execution_staging_attempts WHERE run_id=%s',
                     (run['id'],))


def test_runtime_destination_is_pinned_at_intent_and_checked_by_host_gate(
        review_project, tmp_path, admin, monkeypatch):
    monkeypatch.setenv('ETL_AI_P4_RUNTIME_STAGE', 'enabled')
    _, _, _, run, task, _ = consumed(review_project, tmp_path,
                                     admin, monkeypatch)
    with connect() as conn:
        plan = conn.execute('SELECT snapshot FROM execution_publication_plans WHERE run_id=%s',
                            (run['id'],)).fetchone()['snapshot']
    assert plan['staging_schema'] == RUNTIME_STAGING_SCHEMA
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    monkeypatch.delenv('ETL_AI_P4_RUNTIME_STAGE')
    with pytest.raises(DomainError) as changed:
        invoke(task)
    assert changed.value.code == 'P4_PUBLICATION_BASIS_CHANGED'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_staging_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 0
    monkeypatch.setenv('ETL_AI_P4_RUNTIME_STAGE', 'enabled')
    prepared = invoke(task)
    assert prepared['manifest']['staging_schema'] == RUNTIME_STAGING_SCHEMA
    statement = gate.task_binding_sql(str(task['id']), str(task['worker_id']),
                                      task['epoch'], task['lease_token'],
                                      phase='STAGING_STARTED')
    assert "z.staging_manifest->>'staging_schema'=p.snapshot->>'staging_schema'" in statement
    with connect() as conn:
        binding = conn.execute(statement).fetchone()['json_build_object']
    assert binding['run_id'] == run['id']
    assert binding['staging_schema'] == RUNTIME_STAGING_SCHEMA


def test_attempt_fences_lease_pause_and_source_change(review_project, tmp_path,
                                                      admin, monkeypatch):
    _, _, _, run, task, _ = consumed(review_project, tmp_path,
                                     admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    with pytest.raises(DomainError) as wrong:
        p4_staging_attempt.prepare_once(task['id'], task['worker_id'],
                                        task['epoch'], 'wrong')
    assert wrong.value.code == 'WORKER_FENCED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=true')
    with pytest.raises(DomainError) as paused:
        invoke(task)
    assert paused.value.code == 'EXECUTION_PAUSED'
    with connect() as conn:
        conn.execute('UPDATE queue_control SET paused=false')
    original = p3_candidates._source_bytes

    def changed_source(*args):
        sources = original(*args)
        key = next(iter(sources))
        assert b'10.25' in sources[key]
        sources[key] = sources[key].replace(b'10.25', b'11.25', 1)
        return sources

    monkeypatch.setattr(p3_candidates, '_source_bytes', changed_source)
    with pytest.raises(DomainError) as changed:
        invoke(task)
    assert changed.value.code == 'P4_CANDIDATE_INTEGRITY'
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_staging_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 0


def test_attempt_audit_failure_rolls_back_reservation(review_project, tmp_path,
                                                      admin, monkeypatch):
    _, _, _, run, task, _ = consumed(review_project, tmp_path,
                                     admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    monkeypatch.setattr(p4_staging_attempt, 'emit', lambda *_args, **_kwargs: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        invoke(task)
    with connect() as conn:
        assert conn.execute('SELECT count(*) n FROM execution_staging_attempts WHERE run_id=%s',
                            (run['id'],)).fetchone()['n'] == 0


def test_started_host_gate_requires_consumed_attempt_and_live_lease(
        review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, _ = consumed(review_project, tmp_path,
                                     admin, monkeypatch)
    statements = []

    def isolated_psql(args, **_kwargs):
        if args[:2] == ['docker', 'compose']:
            return SimpleNamespace(stdout='isolated-db')
        assert args[:4] == ['docker', 'exec', 'isolated-db', 'psql']
        statement = args[args.index('-c') + 1]
        statements.append(statement)
        with connect() as conn:
            row = conn.execute(statement).fetchone()
        return SimpleNamespace(stdout=json.dumps(row['json_build_object']) if row else '')

    monkeypatch.setattr(gate.subprocess, 'run', isolated_psql)
    with pytest.raises(RuntimeError, match='lease not current'):
        gate.task_binding(str(task['id']), str(task['worker_id']),
                          task['epoch'], task['lease_token'], phase='STAGING_STARTED')
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    invoke(task)
    with pytest.raises(RuntimeError, match='lease not current'):
        gate.task_binding(str(task['id']), str(task['worker_id']),
                          task['epoch'], task['lease_token'])
    binding = gate.task_binding(str(task['id']), str(task['worker_id']),
                                task['epoch'], task['lease_token'],
                                phase='STAGING_STARTED')
    assert binding['run_id'] == run['id'] and binding['task_id'] == str(task['id'])
    assert binding['staging_manifest_digest'] and binding['bound_hpl_sha256']
    assert "x.state='CONSUMED'" in statements[-1]
    assert 'JOIN execution_staging_attempts z' in statements[-1]
    monkeypatch.setattr(gate, 'checked_connection', lambda *_: (
        {'result': 'P4_CONNECTION_GATE_PASS'}, ('stable',)))
    assert gate.check_started_task(str(task['id']), str(task['worker_id']),
                                   task['epoch'], task['lease_token'])['result'] == (
                                       'P4_STAGING_BOUND_CHECK_PASS')
    with connect() as conn:
        conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",
                     (task['id'],))
    with pytest.raises(RuntimeError, match='lease not current'):
        gate.task_binding(str(task['id']), str(task['worker_id']),
                          task['epoch'], task['lease_token'], phase='STAGING_STARTED')


def test_bridge_bundle_contains_only_bound_bytes_and_rejects_source_tamper(
        review_project, tmp_path, admin, monkeypatch):
    _, _, _, run, task, _ = consumed(review_project, tmp_path,
                                     admin, monkeypatch)
    monkeypatch.setenv('ETL_AI_P4_STAGING_PREPARE', 'enabled')
    prepared = invoke(task)
    members = p4_worker_bridge.bundle_members(prepared)
    output = BytesIO()
    with tarfile.open(fileobj=output, mode='w') as archive:
        for name, content in members:
            p4_worker_bridge._add(archive, name, content)
    with tarfile.open(fileobj=BytesIO(output.getvalue())) as archive:
        assert archive.getnames() == ['bundle.json', 'bound.hpl', 'source-01']
        envelope = json.load(archive.extractfile('bundle.json'))
        assert envelope['run_id'] == run['id']
        assert envelope['task_id'] == str(task['id'])
        assert envelope['manifest']['bound_hpl_sha256'] == sha256(
            archive.extractfile('bound.hpl').read()).hexdigest()
        assert envelope['source_files'][0]['sha256'] == sha256(
            archive.extractfile('source-01').read()).hexdigest()
        assert task['lease_token'].encode() not in output.getvalue()
    scope = {'run_id': run['id'], 'task_id': str(task['id']),
             'epoch': task['epoch'],
             'staging_manifest_digest': prepared['manifest']['manifest_digest'],
             'bound_hpl_sha256': prepared['manifest']['bound_hpl_sha256']}
    checked, files = guard.read_archive(output.getvalue(), **scope)
    assert checked['manifest']['staging_table'] == 'stg_' + run['id'].replace('-', '')
    assert files['bound.hpl'] == prepared['hpl']
    with pytest.raises(ValueError, match='task scope mismatch'):
        guard.read_archive(output.getvalue(), **{**scope,
                           'task_id': str(task['worker_id'])})
    with pytest.raises(ValueError, match='manifest integrity'):
        guard.read_archive(output.getvalue(), **{**scope,
                           'staging_manifest_digest': '0' * 64})
    with BytesIO() as unsafe:
        with tarfile.open(fileobj=unsafe, mode='w') as archive:
            p4_worker_bridge._add(archive, '../bound.hpl', prepared['hpl'])
        with pytest.raises(ValueError, match='unsafe tar member'):
            guard.read_archive(unsafe.getvalue(), **scope)
    bad = {**prepared, 'sources': {
        node_id: content + b'changed' for node_id, content in prepared['sources'].items()}}
    with pytest.raises(DomainError) as changed:
        p4_worker_bridge.bundle_members(bad)
    assert changed.value.code == 'P4_STAGING_SOURCE_INTEGRITY'
