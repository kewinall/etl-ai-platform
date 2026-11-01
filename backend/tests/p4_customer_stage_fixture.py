"""Isolated approved P0 customer API Run for one physical staging attempt."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

import psycopg
import pytest
from app.db import connect
from app.identity import bootstrap_token
from app.migrate import migrate
from psycopg.conninfo import make_conninfo
from test_auth import ORIGIN, activate, client, create_user, sign_in
from test_p4_p0_customer_api_run import prepare_customer_run
from test_reviews import SPEC

fmt = sys.argv[1]
if fmt not in {'CSV', 'XLSX'}:
    raise SystemExit('fixed P0 source format required')
mode = sys.argv[2] if len(sys.argv) > 2 else 'stage'
if mode not in {'stage', 'publish'}:
    raise SystemExit('fixed P4 customer mode required')
original = os.environ['ETL_AI_DATABASE_URL']
with psycopg.connect(original) as conn:
    conn.execute('CREATE SCHEMA p4_customer_stage')
os.environ['ETL_AI_DATABASE_URL'] = make_conninfo(
    original, options='-csearch_path=p4_customer_stage')
migrate()

with tempfile.TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
    root = Path(directory)
    key = root / 'identity-key'
    key.write_bytes(secrets.token_bytes(32))
    os.environ.update(ETL_AI_IDENTITY_KEY_FILE=str(key), ETL_AI_ORIGIN=ORIGIN,
                      ETL_AI_MODE='trial_http')
    platform = client()
    password = secrets.token_urlsafe(20)
    assert activate(platform, bootstrap_token(), 'p4-customer-owner', password).status_code == 200
    assert sign_in(platform, 'p4-customer-owner', password).status_code == 200
    owner, _, owner_id = create_user(platform, roles=[
        'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner'])
    project = platform.post('/api/projects', json={
        'name': 'P4 customer stage', 'owner_id': owner_id}).json()['id']
    base = f'/api/projects/{project}'
    assert owner.put(base + f'/members/{owner_id}', json={'roles': [
        'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner']}).status_code == 200
    environment = owner.post(base + '/environments', json={
        'name': 'Customer trial', 'mode': 'TRIAL'}).json()['id']
    assert owner.put(base + f'/environments/{environment}/grants/{owner_id}',
                     json={'actions': ['review']}).status_code == 200
    job = owner.post(base + '/jobs', json={'name': 'P4 customer stage'}).json()['id']
    revision = owner.post(base + f'/jobs/{job}/revisions', json={'spec': SPEC},
                          headers={'If-Match': '"0"'}).json()['id']
    artifact = owner.post(base + '/artifacts', json={
        'revision_id': revision, 'filename': 'requirements.txt',
        'content': '合成 P4 客戶 staging 測試證據。'}).json()['id']
    s2 = {'revision_id': revision, 'environment_id': environment, 'stage': 2,
          'reviewer_id': owner_id,
          'evidence': [{'artifact_id': artifact, 'kind': 'requirements'}]}
    review_project = (platform, owner, owner_id, base, job, s2)
    prepared = prepare_customer_run(review_project, root,
                                    (platform, None, None), patch, fmt,
                                    stage_prepare=False)
    run = prepared['run']
    task = prepared['queued']
    print(json.dumps({'ready': {
        'format': fmt, 'run_id': run['id'], 'task_id': task['id'],
        'database_url': os.environ['ETL_AI_DATABASE_URL'],
        'identity_key_file': str(key)}}), flush=True)
    completion = json.loads(sys.stdin.readline())
    assert completion == {'command': 'done', 'task_id': task['id']}
    with connect() as conn:
        grant = conn.execute('SELECT state FROM execution_grants WHERE run_id=%s',
                             (run['id'],)).fetchone()
        queued = conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                              (task['id'],)).fetchone()
        stage = conn.execute('''SELECT verifier_profile,hop_output_rows,
            verifier_rows,evidence FROM execution_staging_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()
        publication = conn.execute('''SELECT count(*) n FROM execution_publication_attempts
            WHERE run_id=%s''', (run['id'],)).fetchone()['n']
        final = conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE run_id=%s''', (run['id'],)).fetchone()['n']
        final_row = conn.execute('''SELECT verifier_profile,final_rows,ledger_rows,
            verdict,evidence FROM execution_final_verifications WHERE run_id=%s''',
            (run['id'],)).fetchone()
    assert grant['state'] == 'CONSUMED'
    assert queued['status'] == 'RUNNING'
    assert stage['verifier_profile'] == 'P4_RUN_CUSTOMER_COUNT_V1'
    assert stage['hop_output_rows'] == stage['verifier_rows'] == 2
    assert stage['evidence']['value_oracle'] == 'PASS'
    expected = 1 if mode == 'publish' else 0
    assert publication == final == expected
    if mode == 'publish':
        assert final_row['verifier_profile'] == 'P4_RUN_CUSTOMER_COUNT_V1'
        assert final_row['final_rows'] == 2 and final_row['ledger_rows'] == 1
        assert final_row['verdict'] == 'PASS'
        assert final_row['evidence']['read_only'] is True
        assert final_row['evidence']['external_result'] == 'UNKNOWN'
    else:
        assert final_row is None
    print(json.dumps({'verified': {'format': fmt, 'run_id': run['id'],
        'task_id': task['id'], 'grant': grant['state'],
        'stage': 'INDEPENDENT_PASS', 'rows': 2,
        'publication_attempts': publication, 'final_receipts': final,
        'external_result': 'UNKNOWN'}}), flush=True)
    prepared['operator'].close()
    owner.close()
    platform.close()
