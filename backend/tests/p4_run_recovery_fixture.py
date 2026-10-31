"""Seed and independently verify a consumed grant and physical publication scope."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from app import (
    p4_final_verification,
    p4_publication_attempt,
    p4_reconciliation,
    p4_staging_attempt,
    p4_staging_verification,
    p4_write_intent,
    queue,
)
from app.contracts import DomainError, digest
from app.db import connect
from app.identity import bootstrap_token
from app.migrate import migrate
from app.p4_publication_contract import synthetic_contract
from psycopg.conninfo import make_conninfo
from test_auth import ORIGIN, activate, client, create_user, sign_in
from test_execution_runs import setup_run
from test_reviews import SPEC

mode = sys.argv[1]
assert mode in {'seed', 'verify', 'serve-controller', 'serve-controller-runtime',
                'serve-controller-runtime-absent'}
controller_modes = {'serve-controller', 'serve-controller-runtime',
                    'serve-controller-runtime-absent'}
runtime_modes = {'serve-controller-runtime', 'serve-controller-runtime-absent'}
absent = mode == 'serve-controller-runtime-absent'
t09 = None
original = os.environ['ETL_AI_DATABASE_URL']
if mode == 'seed' or mode in controller_modes:
    with psycopg.connect(original) as conn:
        conn.execute('CREATE SCHEMA p4_run_recovery')
os.environ['ETL_AI_DATABASE_URL'] = make_conninfo(
    original, options='-csearch_path=p4_run_recovery')
migrate()

if mode == 'seed' or mode in controller_modes:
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
        runtime = mode in runtime_modes
        if runtime:
            os.environ['ETL_AI_P4_RUNTIME_STAGE'] = 'enabled'
        _, _, operator, _, _, _, _, _, route, approval = setup_run(
            review_project, root, (platform, None, None),
            target_schema='etl_ai_p4_synthetic' if runtime else 'synthetic',
            connection_ref='aiserver_trial' if runtime else 'trial')
        response = operator.post(route, json=approval, headers={'If-Match': '"2"'})
        assert response.status_code == 201, response.text
        run = response.json()
        response = operator.post(base + '/queue', json={
            'job_id': job, 'revision_id': run['revision_id'],
            'environment_id': run['environment_id'], 'kind': 'HOP',
            'purpose': 'EXECUTE', 'run_id': run['id']})
        assert response.status_code == 201, response.text
        if mode in controller_modes:
            print(json.dumps({'ready': {
                'run_id': run['id'], 'task_id': response.json()['id'],
                'database_url': os.environ['ETL_AI_DATABASE_URL'],
                'artifact_root': os.environ['ETL_AI_ARTIFACT_ROOT'],
                'identity_key_file': str(key)}}), flush=True)
            completion = json.loads(sys.stdin.readline())
            if (completion.get('command') != 'done' or
                    completion.get('task_id') != response.json()['id']):
                raise RuntimeError('controller fixture not completed')
            pending = operator.post(base + '/queue', json={
                'job_id': job, 'revision_id': run['revision_id'],
                'environment_id': run['environment_id'],
                'kind': 'HOP', 'purpose': 'CONTROLLED_TEST'})
            assert pending.status_code == 201, pending.text
            with connect() as conn:
                conn.execute('''UPDATE queue_tasks
                    SET heartbeat_at=now()-interval '61 seconds'
                    WHERE id=%s AND status='RUNNING' ''',
                    (completion['task_id'],))
            assert queue.claim('HOP', uuid4(), 'CONTROLLED_TEST') is None
            assert queue.claim('HOP', uuid4(), 'P4_EXECUTION') is None
            with connect() as conn:
                old = conn.execute('SELECT status,epoch FROM queue_tasks WHERE id=%s',
                                   (completion['task_id'],)).fetchone()
                new = conn.execute('SELECT status FROM queue_tasks WHERE id=%s',
                                   (pending.json()['id'],)).fetchone()
                final_row = conn.execute('''SELECT evidence
                    FROM execution_final_verifications WHERE task_id=%s''',
                    (completion['task_id'],)).fetchone()
                final_evidence = final_row['evidence'] if final_row else None
            assert old['status'] == 'UNKNOWN' and old['epoch'] == completion['epoch']
            assert new['status'] == 'QUEUED'
            try:
                queue.worker_update(UUID(completion['task_id']),
                                    UUID(completion['worker_id']),
                                    completion['epoch'],
                                    completion['lease_token'])
            except DomainError as error:
                assert error.code == 'WORKER_FENCED'
            else:
                raise RuntimeError('P4 T09 stale heartbeat accepted')
            if final_evidence is not None:
                try:
                    p4_final_verification.record(
                        UUID(completion['task_id']), UUID(completion['worker_id']),
                        completion['epoch'], completion['lease_token'], final_evidence)
                except DomainError as error:
                    assert error.code == 'WORKER_FENCED'
                else:
                    raise RuntimeError('P4 T09 stale final receipt accepted')
            else:
                assert absent
            t09 = {'t09_stale_worker_fenced': 'PASS',
                   't09_new_hop_blocked': 'PASS'}
            requested = operator.post(
                base + f'/queue/{completion["task_id"]}/reconciliation-p4',
                json={'reason': '失聯外部提交狀態須重新獨立核對。'},
                headers={'Idempotency-Key': 'p4-e2e-reconciliation-request'})
            assert requested.status_code == 201, requested.text
            print(json.dumps({'reconciliation_ready': {
                'task_id': completion['task_id'],
                'request_id': requested.json()['request_id']}}), flush=True)
            observed = json.loads(sys.stdin.readline())
            assert observed.get('command') == 'observed'
            detail = operator.get(base + f'/queue/{completion["task_id"]}/reconciliation-p4')
            assert detail.status_code == 200, detail.text
            assert detail.json()['status'] == (
                'VERIFIED_ABSENT' if absent else 'VERIFIED_COMMITTED')
            assert detail.json()['proof_id'] == observed['proof_id']
            assert detail.json()['proof_digest'] == observed['proof_digest']
            confirmed = operator.post(
                base + f'/queue/{completion["task_id"]}/reconciliation-p4/confirm',
                json={'proof_id': observed['proof_id'],
                      'proof_digest': observed['proof_digest'],
                      'reason': ('舊 writer 已永久封鎖，獨立核對 final 與 ledger 均為零筆。'
                                 if absent else
                                 '舊 writer 已停止，獨立核對 final 與 ledger 各一筆。')},
                headers={'Idempotency-Key': 'p4-e2e-reconciliation-confirm'})
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()['status'] == ('FAILED' if absent else 'SUCCEEDED')
            next_hop = queue.claim('HOP', uuid4(), 'CONTROLLED_TEST')
            assert next_hop and str(next_hop['id']) == pending.json()['id']
            try:
                queue.worker_update(UUID(completion['task_id']),
                                    UUID(completion['worker_id']),
                                    completion['epoch'], completion['lease_token'])
            except DomainError as error:
                assert error.code == 'WORKER_FENCED'
            else:
                raise RuntimeError('P4 old worker revived after confirmation')
            t09.update(t09_reobserved_absent='PASS' if absent else None,
                       t09_reobserved_committed='PASS' if not absent else None,
                       t09_human_confirmed='PASS',
                       t09_slot_released_after_proof='PASS')
            operator.close()
            owner.close()
            platform.close()
        else:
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
            # This isolated backup fixture seeds a synthetic receipt to prove
            # nonempty persistence; real Vertica verification is exercised by
            # scripts/test_p4_api_run_vertica.py instead.
            os.environ['ETL_AI_P4_STAGE_RECEIPT'] = 'enabled'
            facts = {
                'profile': p4_staging_verification.PROFILE,
                'run_id': run['id'], 'task_id': str(claimed['id']),
                'epoch': claimed['epoch'], 'intent_id': intent['intent_id'],
                'staging_manifest_digest': bundle['manifest']['manifest_digest'],
                'bound_hpl_sha256': bundle['manifest']['bound_hpl_sha256'],
                'staging_table': bundle['manifest']['staging_table'],
                'hop_output_rows': 1, 'verifier_rows': 1,
                'value_oracle': 'PASS', 'read_only': True,
                'final_write': False, 'verifier_role': 'etl_ai_p0_verifier',
                'verifier_image_sha256': p4_staging_verification.IMAGE_SHA256,
                'verifier_program_sha256': p4_staging_verification.PROGRAM_SHA256,
            }
            receipt = p4_staging_verification.record(
                claimed['id'], claimed['worker_id'], claimed['epoch'],
                claimed['lease_token'], facts)
            assert receipt['status'] == 'STAGING_VERIFIED'
            os.environ['ETL_AI_P4_PUBLICATION_ATTEMPT'] = 'enabled'
            reserved = p4_publication_attempt.reserve_once(
                claimed['id'], claimed['worker_id'], claimed['epoch'],
                claimed['lease_token'])
            assert reserved['status'] == 'PUBLICATION_ATTEMPT_RESERVED'
            # Backup-only synthetic receipt: actual external final verification
            # is exercised by scripts/test_p4_api_run_vertica.py.
            contract = reserved['contract']
            os.environ['ETL_AI_P4_FINAL_RECEIPT'] = 'enabled'
            final = p4_final_verification.record(
                claimed['id'], claimed['worker_id'], claimed['epoch'],
                claimed['lease_token'], {
                    'profile': contract['profile'], 'project_id': contract['project_id'],
                    'run_id': contract['run_id'], 'task_id': contract['task_id'],
                    'epoch': contract['epoch'], 'intent_id': contract['intent_id'],
                    'contract_digest': reserved['contract_digest'],
                    'staging_evidence_digest': contract['staging_evidence_digest'],
                    'batch_key': contract['batch_key'], 'scope_key': contract['scope_key'],
                    'target_schema': contract['target_schema'],
                    'target_table': contract['target_table'],
                    'expected_rows': contract['expected_rows'],
                    'final_rows': 1, 'ledger_rows': 1, 'verdict': 'PASS',
                    'read_only': True, 'verifier_role': 'etl_ai_p0_verifier',
                    'verifier_image_sha256': p4_final_verification.IMAGE_SHA256,
                    'verifier_program_sha256': p4_final_verification.PROGRAM_SHA256,
                    'writer_ack': 'UNKNOWN', 'external_result': 'UNKNOWN',
                    'automatic_replay': False,
                })
            assert final['status'] == 'FINAL_VERIFIED'
            with connect() as conn:
                conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' "
                             'WHERE id=%s', (claimed['id'],))
            requested = operator.post(
                base + f'/queue/{claimed["id"]}/reconciliation-p4',
                json={'reason': '備份還原用合成人工核對請求。'},
                headers={'Idempotency-Key': 'p4-restore-reconciliation'})
            assert requested.status_code == 201, requested.text
            assert requested.json()['status'] == 'AWAITING_EXTERNAL_PROOF'
            # Backup-only synthetic receipt. The isolated Vertica test runs
            # the real stopped-writer and verifier path separately.
            os.environ['ETL_AI_P4_RECONCILE_OBSERVER'] = 'enabled'
            scope = p4_reconciliation.observation_scope(claimed['id'])
            assert scope['staging_schema'] == 'etl_ai_p4_trial'
            proof = p4_reconciliation.record_observation(claimed['id'], {
                **{key: value for key, value in scope.items()
                   if key != 'staging_schema'},
                'verifier_image_sha256': p4_final_verification.IMAGE_SHA256,
                'verifier_program_sha256': p4_final_verification.PROGRAM_SHA256,
                'final_rows': 1, 'ledger_rows': 1, 'read_only': True,
                'verdict': 'VERIFIED_COMMITTED',
                'writer_container_name': 'etl-ai-p4-final-' + claimed['id'].hex,
                'writer_process_state': 'ABSENT',
                'automatic_replay': False,
            })
            assert proof['status'] == 'VERIFIED_COMMITTED'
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
    assert row['state'] == 'CONSUMED'
    assert row['status'] == ('FAILED' if absent else
                             'SUCCEEDED' if mode in controller_modes else 'UNKNOWN')
    assert row['consumed_at'] and row['epoch'] == 1
    assert row['run_fingerprint'] == row['fingerprint']
    assert row['snapshot']['scope']['table'] == 'copied'
    assert row['staging_manifest']['bound_hpl_sha256'] == row['bound_hpl_sha256']
    assert row['staging_manifest']['manifest_digest'] == row['staging_manifest_digest']
    verification = conn.execute('''SELECT evidence_digest,verdict
        FROM execution_staging_verifications WHERE intent_id=%s''',
        (row['intent_id'],)).fetchone()
    assert verification and verification['verdict'] == 'PASS'
    publication = synthetic_contract(
        conn.execute('SELECT * FROM execution_publication_plans WHERE intent_id=%s',
                     (row['intent_id'],)).fetchone(),
        conn.execute('SELECT * FROM execution_staging_attempts WHERE intent_id=%s',
                     (row['intent_id'],)).fetchone(),
        conn.execute('SELECT * FROM execution_staging_verifications WHERE intent_id=%s',
                     (row['intent_id'],)).fetchone())
    publication_attempt = conn.execute('''SELECT * FROM execution_publication_attempts
        WHERE intent_id=%s''', (row['intent_id'],)).fetchone()
    assert publication_attempt
    assert publication_attempt['contract'] == publication
    assert publication_attempt['contract_digest'] == digest(publication)
    assert publication_attempt['external_result'] == 'UNKNOWN'
    final_verification = conn.execute('''SELECT * FROM execution_final_verifications
        WHERE intent_id=%s''', (row['intent_id'],)).fetchone()
    if absent:
        assert final_verification is None
    else:
        assert final_verification
        assert final_verification['contract_digest'] == publication_attempt['contract_digest']
        assert final_verification['evidence_digest'] == digest(final_verification['evidence'])
        assert final_verification['verdict'] == 'PASS'
        assert final_verification['external_result'] == 'UNKNOWN'
    request = conn.execute('''SELECT id,run_id,task_id,epoch,worker_id
        FROM execution_reconciliation_requests WHERE task_id=%s''',
        (row['task_id'],)).fetchone()
    if mode in controller_modes:
        assert request and request['run_id'] == row['id']
        assert row['status'] == ('FAILED' if absent else 'SUCCEEDED')
        proof = conn.execute('''SELECT * FROM execution_reconciliation_observations
            WHERE request_id=%s''', (request['id'],)).fetchone()
        assert proof and proof['evidence_digest'] == digest(proof['evidence'])
        assert proof['verdict'] == ('VERIFIED_ABSENT' if absent else 'VERIFIED_COMMITTED')
    else:
        assert request and request['run_id'] == row['id']
        assert request['task_id'] == row['task_id']
        assert request['epoch'] == row['epoch']
        assert request['worker_id'] == row['worker_id']
        proof = conn.execute('''SELECT * FROM execution_reconciliation_observations
            WHERE request_id=%s''', (request['id'],)).fetchone()
        assert proof and proof['evidence_digest'] == digest(proof['evidence'])
        assert proof['verdict'] == 'VERIFIED_COMMITTED'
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
        'bound_hpl_sha256': row['bound_hpl_sha256'],
        'verification_digest': verification['evidence_digest'],
        'publication_contract_digest': digest(publication),
        'publication_attempt_digest': (publication_attempt['contract_digest']
                                       if publication_attempt else None),
        'final_evidence_digest': (final_verification['evidence_digest']
                                  if final_verification else None),
        'reconciliation_request_id': str(request['id']) if request else None,
        **(t09 or {})},
        sort_keys=True))
