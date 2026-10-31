"""One Run, one consumed grant, one immutable external staging attempt."""
import os
from hashlib import sha256

import psycopg
import pytest
from app import p3_candidates, p4_staging_attempt, p4_write_intent
from app.contracts import DomainError, digest
from app.db import connect
from test_auth import admin, auth_env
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
