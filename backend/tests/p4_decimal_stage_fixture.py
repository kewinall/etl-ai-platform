"""Isolated approved P0 decimal API Run for one physical staging attempt."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from app import p4_final_verification, p4_publication_attempt, queue
from app.contracts import DomainError
from app.db import connect
from app.identity import bootstrap_token
from app.migrate import migrate
from psycopg.conninfo import make_conninfo
from test_auth import ORIGIN, activate, client, create_user, sign_in
from test_p4_p0_decimal_api_run import prepare_decimal_run
from test_reviews import SPEC

fmt = sys.argv[1]
if fmt not in {'CSV', 'XLSX'}:
    raise SystemExit('fixed P0 source format required')
mode = sys.argv[2] if len(sys.argv) > 2 else 'stage'
if mode not in {'stage', 'publish', 'zero'}:
    raise SystemExit('fixed P4 decimal mode required')
if mode == 'zero' and fmt != 'CSV':
    raise SystemExit('P0 zero source is CSV only')
original = os.environ['ETL_AI_DATABASE_URL']
with psycopg.connect(original) as conn:
    conn.execute('CREATE SCHEMA p4_decimal_stage')
os.environ['ETL_AI_DATABASE_URL'] = make_conninfo(
    original, options='-csearch_path=p4_decimal_stage')
migrate()

with tempfile.TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
    root = Path(directory)
    key = root / 'identity-key'
    key.write_bytes(secrets.token_bytes(32))
    os.environ.update(ETL_AI_IDENTITY_KEY_FILE=str(key), ETL_AI_ORIGIN=ORIGIN,
                      ETL_AI_MODE='trial_http')
    platform = client()
    password = secrets.token_urlsafe(20)
    assert activate(platform, bootstrap_token(), 'p4-decimal-owner', password).status_code == 200
    assert sign_in(platform, 'p4-decimal-owner', password).status_code == 200
    owner, _, owner_id = create_user(platform, roles=[
        'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner'])
    project = platform.post('/api/projects', json={
        'name': 'P4 decimal stage', 'owner_id': owner_id}).json()['id']
    base = f'/api/projects/{project}'
    assert owner.put(base + f'/members/{owner_id}', json={'roles': [
        'project_admin', 'editor', 'reviewer', 'data_reader', 'source_owner']}).status_code == 200
    environment = owner.post(base + '/environments', json={
        'name': 'Decimal trial', 'mode': 'TRIAL'}).json()['id']
    assert owner.put(base + f'/environments/{environment}/grants/{owner_id}',
                     json={'actions': ['review']}).status_code == 200
    job = owner.post(base + '/jobs', json={'name': 'P4 decimal stage'}).json()['id']
    revision = owner.post(base + f'/jobs/{job}/revisions', json={'spec': SPEC},
                          headers={'If-Match': '"0"'}).json()['id']
    artifact = owner.post(base + '/artifacts', json={
        'revision_id': revision, 'filename': 'requirements.txt',
        'content': '合成 P4 客戶 staging 測試證據。'}).json()['id']
    s2 = {'revision_id': revision, 'environment_id': environment, 'stage': 2,
          'reviewer_id': owner_id,
          'evidence': [{'artifact_id': artifact, 'kind': 'requirements'}]}
    review_project = (platform, owner, owner_id, base, job, s2)
    prepared = prepare_decimal_run(review_project, root,
                                    (platform, None, None), patch, fmt,
                                    stage_prepare=False,
                                    variant='zero' if mode == 'zero' else 'five')
    run = prepared['run']
    task = prepared['queued']
    print(json.dumps({'ready': {
        'format': fmt, 'run_id': run['id'], 'task_id': task['id'],
        'database_url': os.environ['ETL_AI_DATABASE_URL'],
        'identity_key_file': str(key)}}), flush=True)
    completion = json.loads(sys.stdin.readline())
    assert completion.get('command') == 'done' and completion.get('task_id') == task['id']
    if mode == 'stage':
        assert completion == {'command': 'done', 'task_id': task['id']}
    elif mode == 'publish':
        assert set(completion) == {'command', 'task_id', 'worker_id', 'epoch',
                                   'lease_token'}
        pending = prepared['operator'].post(base + '/queue', json={
            'job_id': job, 'revision_id': run['revision_id'],
            'environment_id': run['environment_id'],
            'kind': 'HOP', 'purpose': 'CONTROLLED_TEST'})
        assert pending.status_code == 201, pending.text
        with connect() as conn:
            conn.execute('''UPDATE queue_tasks
                SET heartbeat_at=now()-interval '61 seconds'
                WHERE id=%s AND status='RUNNING' ''', (task['id'],))
        assert queue.claim('HOP', uuid4(), 'CONTROLLED_TEST') is None
        assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
        with connect() as conn:
            old = conn.execute('SELECT status,epoch FROM queue_tasks WHERE id=%s',
                               (task['id'],)).fetchone()
            new = conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                               (pending.json()['id'],)).fetchone()
            final_evidence = conn.execute('''SELECT evidence
                FROM execution_final_verifications WHERE task_id=%s''',
                (task['id'],)).fetchone()['evidence']
        assert old['status'] == 'UNKNOWN' and old['epoch'] == completion['epoch']
        assert new['status'] == 'QUEUED'
        for stale in (
            lambda: queue.worker_update(UUID(task['id']),
                                        UUID(completion['worker_id']),
                                        completion['epoch'], completion['lease_token']),
            lambda: p4_final_verification.record(
                UUID(task['id']), UUID(completion['worker_id']),
                completion['epoch'], completion['lease_token'], final_evidence),
        ):
            try:
                stale()
            except DomainError as error:
                assert error.code == 'WORKER_FENCED'
            else:
                raise RuntimeError('P4 decimal stale worker was accepted')
        requested = prepared['operator'].post(
            base + f'/queue/{task["id"]}/reconciliation-p4',
            json={'reason': '客戶來源 Run 失聯後須獨立核對外部提交。'},
            headers={'Idempotency-Key': 'p4-decimal-reconciliation-request'})
        assert requested.status_code == 201, requested.text
        print(json.dumps({'reconciliation_ready': {
            'task_id': task['id'], 'request_id': requested.json()['request_id']}}),
            flush=True)
        observed = json.loads(sys.stdin.readline())
        assert observed.get('command') == 'observed'
        detail = prepared['operator'].get(
            base + f'/queue/{task["id"]}/reconciliation-p4')
        assert detail.status_code == 200, detail.text
        assert detail.json()['status'] == 'VERIFIED_COMMITTED'
        assert detail.json()['proof_id'] == observed['proof_id']
        assert detail.json()['proof_digest'] == observed['proof_digest']
        confirmed = prepared['operator'].post(
            base + f'/queue/{task["id"]}/reconciliation-p4/confirm',
            json={'proof_id': observed['proof_id'],
                  'proof_digest': observed['proof_digest'],
                  'reason': '舊 writer 已停止，獨立核對五筆結果與一筆 ledger。'},
            headers={'Idempotency-Key': 'p4-decimal-reconciliation-confirm'})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()['status'] == 'SUCCEEDED'
        next_hop = queue.claim('HOP', uuid4(), 'CONTROLLED_TEST')
        assert next_hop and str(next_hop['id']) == pending.json()['id']
        try:
            queue.worker_update(UUID(task['id']), UUID(completion['worker_id']),
                                completion['epoch'], completion['lease_token'])
        except DomainError as error:
            assert error.code == 'WORKER_FENCED'
        else:
            raise RuntimeError('P4 decimal stale worker revived')
    else:
        assert set(completion) == {'command', 'task_id', 'worker_id', 'epoch',
                                   'lease_token'}
    if mode == 'zero':
        try:
            p4_publication_attempt.reserve_once(
                UUID(task['id']), UUID(completion['worker_id']),
                completion['epoch'], completion['lease_token'])
        except DomainError as error:
            assert error.code == 'P4_PUBLICATION_CONTRACT_INVALID'
        else:
            raise RuntimeError('zero-source publication was accepted')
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
    assert queued['status'] == ('SUCCEEDED' if mode == 'publish' else 'RUNNING')
    assert stage['verifier_profile'] == ('P4_RUN_P0_DECIMAL_ZERO_V1'
                                         if mode == 'zero' else 'P4_RUN_P0_DECIMAL_V1')
    assert stage['hop_output_rows'] == stage['verifier_rows'] == (0 if mode == 'zero' else 5)
    assert stage['evidence']['value_oracle'] == 'PASS'
    expected = 1 if mode == 'publish' else 0
    assert publication == final == expected
    if mode == 'publish':
        assert final_row['verifier_profile'] == 'P4_RUN_P0_DECIMAL_V1'
        assert final_row['final_rows'] == 5 and final_row['ledger_rows'] == 1
        assert final_row['verdict'] == 'PASS'
        assert final_row['evidence']['read_only'] is True
        assert final_row['evidence']['external_result'] == 'UNKNOWN'
    else:
        assert final_row is None
    print(json.dumps({'verified': {'format': fmt, 'run_id': run['id'],
        'task_id': task['id'], 'grant': grant['state'],
        'stage': 'INDEPENDENT_PASS', 'rows': 0 if mode == 'zero' else 5,
        'publication_attempts': publication, 'final_receipts': final,
        'external_result': 'UNKNOWN',
        'reconciliation': 'HUMAN_CONFIRMED' if mode == 'publish' else None}}),
        flush=True)
    prepared['operator'].close()
    owner.close()
    platform.close()
