"""Seed and independently verify a consumed grant and physical publication scope."""
import json
import os
import secrets
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

import psycopg
from app import p4_staging_attempt, p4_worker_bridge, p4_write_intent, queue
from app.db import connect
from app.identity import bootstrap_token
from app.migrate import migrate
from psycopg.conninfo import make_conninfo
from test_auth import ORIGIN, activate, client, create_user, sign_in
from test_execution_runs import setup_run
from test_p4_activation import gate
from test_reviews import SPEC

mode = sys.argv[1]
assert mode in {'seed', 'verify', 'serve'}
original = os.environ['ETL_AI_DATABASE_URL']
if mode in {'seed', 'serve'}:
    with psycopg.connect(original) as conn:
        conn.execute('CREATE SCHEMA p4_run_recovery')
os.environ['ETL_AI_DATABASE_URL'] = make_conninfo(
    original, options='-csearch_path=p4_run_recovery')
migrate()

if mode in {'seed', 'serve'}:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        key = root / 'identity-key'
        key.write_bytes(secrets.token_bytes(32))
        os.environ.update(ETL_AI_IDENTITY_KEY_FILE=str(key), ETL_AI_ORIGIN=ORIGIN,
                          ETL_AI_MODE='trial_http', ETL_AI_P4_RUN_ISSUANCE='enabled',
                          ETL_AI_P4_QUEUE_BINDING='enabled')
        platform = client()
        password = secrets.token_urlsafe(20)
        assert activate(platform, bootstrap_token(), 'p4-restore-owner', password).status_code == 200
        assert sign_in(platform, 'p4-restore-owner', password).status_code == 200
        owner, _, owner_id = create_user(platform, roles=[
            'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner'])
        project = platform.post('/api/projects', json={
            'name': 'P4 Run recovery', 'owner_id': owner_id}).json()['id']
        base = f'/api/projects/{project}'
        assert owner.put(base + f'/members/{owner_id}', json={'roles': [
            'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner']}).status_code == 200
        environment = owner.post(base + '/environments', json={
            'name': 'Recovery trial', 'mode': 'TRIAL'}).json()['id']
        assert owner.put(base + f'/environments/{environment}/grants/{owner_id}',
                         json={'actions': ['review']}).status_code == 200
        job = owner.post(base + '/jobs', json={'name': 'P4 recovery'}).json()['id']
        revision = owner.post(base + f'/jobs/{job}/revisions', json={'spec': SPEC},
                              headers={'If-Match': '"0"'}).json()['id']
        artifact = owner.post(base + '/artifacts', json={
            'revision_id': revision, 'filename': 'requirements.txt',
            'content': '合成 P4 Run 復原證據。'}).json()['id']
        s2 = {'revision_id': revision, 'environment_id': environment, 'stage': 2,
              'reviewer_id': owner_id,
              'evidence': [{'artifact_id': artifact, 'kind': 'requirements'}]}
        review_project = (platform, owner, owner_id, base, job, s2)
        _, _, operator, _, _, _, _, _, route, approval = setup_run(
            review_project, root, (platform, None, None))
        response = operator.post(route, json=approval, headers={'If-Match': '"2"'})
        assert response.status_code == 201, response.text
        run = response.json()
        response = operator.post(base + '/queue', json={
            'job_id': job, 'revision_id': run['revision_id'],
            'environment_id': run['environment_id'], 'kind': 'HOP',
            'purpose': 'EXECUTE', 'run_id': run['id']})
        assert response.status_code == 201, response.text
        claimed = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
        assert claimed and str(claimed['id']) == response.json()['id']
        os.environ['ETL_AI_P4_WRITE_INTENT'] = 'enabled'
        intent = p4_write_intent.begin_write(claimed['id'],claimed['worker_id'],
                                             claimed['epoch'],claimed['lease_token'])
        assert intent['grant_consumed'] and intent['external_result'] == 'UNKNOWN'
        os.environ['ETL_AI_P4_STAGING_PREPARE'] = 'enabled'
        bundle = p4_staging_attempt.prepare_once(claimed['id'], claimed['worker_id'],
                                                 claimed['epoch'], claimed['lease_token'])
        assert bundle['intent_id'] == intent['intent_id']
        if mode == 'serve':
            target = Path(os.environ['ETL_AI_ARTIFACT_ROOT']) / 'p4-bound-api.tar'
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, 'wb') as output, tarfile.open(
                    fileobj=output, mode='w') as archive:
                for name, content in p4_worker_bridge.bundle_members(bundle):
                    p4_worker_bridge._add(archive, name, content)
            assert claimed['lease_token'].encode() not in target.read_bytes()
            ready = {'run_id': run['id'], 'task_id': str(claimed['id']),
                     'worker_id': str(claimed['worker_id']), 'epoch': claimed['epoch'],
                     'intent_id': intent['intent_id'],
                     'staging_manifest_digest': bundle['manifest']['manifest_digest'],
                     'bound_hpl_sha256': bundle['manifest']['bound_hpl_sha256'],
                     'staging_table': bundle['manifest']['staging_table'],
                     'staging_columns': bundle['manifest']['staging_columns'],
                     'source_rows': [item['source_row_count'] for item in
                                     bundle['manifest']['source_bindings']]}
            stop = threading.Event()
            lost = threading.Event()
            pulses = [0]

            def heartbeat():
                while not stop.wait(10):
                    try:
                        queue.worker_update(claimed['id'], claimed['worker_id'],
                                            claimed['epoch'], claimed['lease_token'])
                        pulses[0] += 1
                    except Exception:  # noqa: BLE001 - any heartbeat failure fences this test
                        lost.set()
                        return

            watcher = threading.Thread(target=heartbeat, daemon=True)
            watcher.start()
            print(json.dumps({'ready': ready}), flush=True)
            while True:
                action = sys.stdin.readline().strip()
                if action == 'gate':
                    query = gate.task_binding_sql(
                        str(claimed['id']), str(claimed['worker_id']),
                        claimed['epoch'], claimed['lease_token'],
                        phase='STAGING_STARTED')
                    with connect() as conn:
                        result = conn.execute(query).fetchone()
                    binding = result['json_build_object'] if result else None
                    passed = bool(binding and
                                  binding['run_id'] == run['id'] and
                                  binding['staging_manifest_digest'] ==
                                  bundle['manifest']['manifest_digest'] and
                                  binding['bound_hpl_sha256'] ==
                                  bundle['manifest']['bound_hpl_sha256'])
                    print(json.dumps({'started_gate': 'PASS' if passed else 'DENIED'}),
                          flush=True)
                elif action == 'done' or not action:
                    break
                else:
                    raise RuntimeError('unknown fixture control action')
            stop.set()
            watcher.join(timeout=3)
            with connect() as conn:
                task_state = conn.execute('''SELECT status,heartbeat_at>now()-interval
                    '20 seconds' AS fresh FROM queue_tasks WHERE id=%s''',
                    (claimed['id'],)).fetchone()
            print(json.dumps({'heartbeat_ok': not lost.is_set() and
                              task_state == {'status': 'RUNNING', 'fresh': True},
                              'heartbeat_count': pulses[0]}),
                  flush=True)
        operator.close()
        owner.close()
        platform.close()

with connect() as conn:
    rows = conn.execute('''SELECT r.id,r.project_id,r.fingerprint,g.state,g.expires_at,
        g.consumed_at,t.id task_id,t.status,t.connection_id,
        w.id intent_id,w.epoch,w.worker_id,w.run_fingerprint,
        p.scope_digest,p.snapshot_digest,p.snapshot,
        s.bound_hpl_sha256,s.staging_manifest_digest,s.staging_manifest
        FROM execution_runs r JOIN execution_grants g ON g.run_id=r.id
        JOIN queue_tasks t ON t.run_id=r.id
        JOIN execution_write_intents w ON w.run_id=r.id AND w.task_id=t.id
        JOIN execution_publication_plans p ON p.intent_id=w.id AND p.run_id=r.id
        JOIN execution_staging_attempts s ON s.intent_id=w.id AND s.run_id=r.id''').fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row['state'] == 'CONSUMED' and row['status'] == 'RUNNING'
    assert row['consumed_at'] and row['epoch'] == 1
    assert row['run_fingerprint'] == row['fingerprint']
    assert row['snapshot']['scope']['table'] == 'copied'
    assert row['staging_manifest']['bound_hpl_sha256'] == row['bound_hpl_sha256']
    assert row['staging_manifest']['manifest_digest'] == row['staging_manifest_digest']
    print(json.dumps({
        'run_id': str(row['id']), 'fingerprint': row['fingerprint'],
        'grant_state': row['state'], 'grant_expires_at': row['expires_at'].isoformat(),
        'task_id': str(row['task_id']), 'task_status': row['status'],
        'intent_id': str(row['intent_id']), 'worker_id': str(row['worker_id']),
        'epoch': row['epoch'], 'consumed_at': row['consumed_at'].isoformat(),
        'connection_id': str(row['connection_id']),
        'scope_digest': row['scope_digest'],
        'publication_plan_digest': row['snapshot_digest'],
        'staging_manifest_digest': row['staging_manifest_digest'],
        'bound_hpl_sha256': row['bound_hpl_sha256']}, sort_keys=True))
