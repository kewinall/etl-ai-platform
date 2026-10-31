"""Seed a real approved synthetic Run with the dedicated runtime destination."""
import os
from uuid import uuid4

import pytest
from app import p4_staging_attempt, p4_write_intent, queue
from app.db import connect
from test_auth import admin, auth_env
from test_execution_runs import setup_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def test_approved_runtime_run_pins_connection_target_and_stage(
        review_project, tmp_path, admin, monkeypatch):
    for flag in ('ETL_AI_P4_RUN_ISSUANCE', 'ETL_AI_P4_QUEUE_BINDING',
                 'ETL_AI_P4_RUNTIME_STAGE', 'ETL_AI_P4_WRITE_INTENT',
                 'ETL_AI_P4_STAGING_PREPARE'):
        monkeypatch.setenv(flag, 'enabled')
    _, _, operator, _, base, job, connection, _, route, approval = setup_run(
        review_project, tmp_path, admin,
        target_schema='etl_ai_p4_synthetic', connection_ref='aiserver_trial')
    issued = operator.post(route, json=approval, headers={'If-Match': '"2"'})
    assert issued.status_code == 201, issued.text
    run = issued.json()
    queued = operator.post(base + '/queue', json={
        'job_id': job, 'revision_id': run['revision_id'],
        'environment_id': run['environment_id'], 'kind': 'HOP',
        'purpose': 'EXECUTE', 'run_id': run['id']})
    assert queued.status_code == 201, queued.text
    claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
    assert claimed and str(claimed['id']) == queued.json()['id']
    intent = p4_write_intent.begin_write(
        claimed['id'], claimed['worker_id'], claimed['epoch'],
        claimed['lease_token'])
    assert intent['grant_consumed'] and intent['external_result'] == 'UNKNOWN'
    bundle = p4_staging_attempt.prepare_once(
        claimed['id'], claimed['worker_id'], claimed['epoch'],
        claimed['lease_token'])
    assert bundle['manifest']['staging_schema'] == 'etl_ai_p4_stage'
    assert bundle['manifest']['run_id'] == run['id']
    with connect() as conn:
        plan = conn.execute('''SELECT snapshot FROM execution_publication_plans
            WHERE run_id=%s''', (run['id'],)).fetchone()['snapshot']
        assert plan['scope']['schema'] == 'etl_ai_p4_synthetic'
        assert plan['scope']['table'] == 'copied'
        assert plan['staging_schema'] == 'etl_ai_p4_stage'
        assert plan['target_spec']['connection_ref'] == 'aiserver_trial'
        assert str(conn.execute('''SELECT connection_id FROM queue_tasks WHERE id=%s''',
                                (claimed['id'],)).fetchone()['connection_id']) == connection['id']
