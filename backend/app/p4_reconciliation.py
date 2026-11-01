"""Human request to investigate a fenced P4 UNKNOWN task.

A request keeps the queue slot. A separate trusted observation and human
confirmation must establish the external outcome before terminal state.
"""
import os
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app import p4_final_verification, queue
from app.access import authorize_data, authorize_environment
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.p4_publication_contract import destination_for
from app.p4_staging_verification import CUSTOMER_PROFILE, DECIMAL_PROFILE, IMAGE_SHA256

OBSERVATION_FIELDS = frozenset({
    'profile', 'project_id', 'run_id', 'task_id', 'epoch', 'worker_id',
    'request_id', 'intent_id', 'contract_digest', 'scope_key',
    'final_evidence_digest', 'verifier_image_sha256',
    'verifier_program_sha256', 'final_rows', 'ledger_rows', 'read_only',
    'verdict', 'writer_container_name', 'writer_process_state',
    'automatic_replay',
})
FENCE_PROGRAM_SHA256 = '7f6c38f9e7fbab54cd9013c0597bc9c503bb79f88257f045ea26e1bca1accd03'
ABSENT_PROGRAM_SHA256 = 'b3c9cf3473dad1f74f25fe0dd00a0f55751e420b21a501f46050de951b4f2285'
RUNTIME_FENCE_PROGRAM_SHA256 = '992a2b12f8258b62722c786352ae2e73646cb68e071c5f9619295d033322046e'
RUNTIME_ABSENT_PROGRAM_SHA256 = '945560bcc31332e195947da4d7d79c2b965ed5c5ad1349d37f08ec106e082b4c'
CUSTOMER_FENCE_PROGRAM_SHA256 = '5c74efa562b0f5243bed8868c9f02a22c3b95a01dcec999d690eb9de84358f62'
CUSTOMER_ABSENT_PROGRAM_SHA256 = '7fe44149314d9aa53114fa484054c7a3687a27db7f6eeab06c809822f194f0a1'
DECIMAL_FENCE_PROGRAM_SHA256 = 'c7b7a5d8eff1c1c70a3084aacffae192f82f423eb8c0f26182de9579efa2f21b'
DECIMAL_ABSENT_PROGRAM_SHA256 = 'f223bcd32c9e4e5752527b058bac92e3f229b8beb6b2e6bfa95a156b85dca19b'
ABSENT_FIELDS = OBSERVATION_FIELDS | {'fence_program_sha256', 'fenced'}


def _observer_enabled():
    if os.environ.get('ETL_AI_P4_RECONCILE_OBSERVER') != 'enabled':
        raise DomainError(409, 'CAPABILITY_NOT_READY',
                          'P4 可信核對程序尚未開放。')


def _basis(conn, task_id):
    queue.lock_control(conn)
    queue.expire(conn)
    task = conn.execute('SELECT * FROM queue_tasks WHERE id=%s FOR UPDATE',
                        (task_id,)).fetchone()
    if (not task or task['status'] != 'UNKNOWN' or task['purpose'] != 'P4_EXECUTION'
            or task['kind'] != 'HOP' or not task['run_id'] or not task['worker_id']):
        raise DomainError(409, 'P4_RECONCILIATION_NOT_UNKNOWN',
                          '找不到可核對的失聯試用工作。')
    request = conn.execute('''SELECT * FROM execution_reconciliation_requests
        WHERE project_id=%s AND task_id=%s''',
        (task['project_id'], task_id)).fetchone()
    attempt = conn.execute('''SELECT * FROM execution_publication_attempts
        WHERE project_id=%s AND task_id=%s''',
        (task['project_id'], task_id)).fetchone()
    final = conn.execute('''SELECT * FROM execution_final_verifications
        WHERE project_id=%s AND task_id=%s''',
        (task['project_id'], task_id)).fetchone()
    if (not request or not attempt
            or request['run_id'] != task['run_id']
            or request['worker_id'] != task['worker_id']
            or request['epoch'] != task['epoch']
            or attempt['run_id'] != task['run_id']
            or attempt['worker_id'] != task['worker_id']
            or attempt['epoch'] != task['epoch']
            or attempt['contract_digest'] != digest(attempt['contract'])
            or attempt['contract']['scope_key'] != attempt['scope_digest']
            or destination_for(attempt['contract'].get('staging_schema'),
                               attempt['contract'].get('profile')) != (
                attempt['contract'].get('target_schema'),
                attempt['contract'].get('target_table'))
            or (final is not None and (
                final['intent_id'] != attempt['intent_id']
                or final['run_id'] != task['run_id']
                or final['worker_id'] != task['worker_id']
                or final['epoch'] != task['epoch']
                or final['contract_digest'] != attempt['contract_digest']
                or final['evidence_digest'] != digest(final['evidence'])))):
        raise DomainError(409, 'P4_RECONCILIATION_SCOPE_CHANGED',
                          '失聯工作與一次性發布證據不一致。')
    return task, request, attempt, final


def observation_scope(task_id: UUID):
    """Internal host bridge only: pin the exact immutable scope before probing."""
    _observer_enabled()
    with connect() as conn:
        task, request, attempt, final = _basis(conn, task_id)
        return {
            'profile': attempt['contract']['profile'],
            'project_id': str(task['project_id']),
            'run_id': str(task['run_id']), 'task_id': str(task_id),
            'epoch': task['epoch'], 'worker_id': str(task['worker_id']),
            'request_id': str(request['id']), 'intent_id': str(attempt['intent_id']),
            'contract_digest': attempt['contract_digest'],
            'scope_key': attempt['scope_digest'],
            'final_evidence_digest': final['evidence_digest'] if final else None,
            'staging_schema': attempt['contract']['staging_schema'],
        }


def _expected(task, request, attempt, final, verdict):
    if verdict not in {'VERIFIED_COMMITTED', 'VERIFIED_ABSENT'}:
        raise DomainError(409, 'P4_OBSERVATION_INVALID', '核對結果不正確。')
    runtime = attempt['contract']['staging_schema'] == 'etl_ai_p4_stage'
    customer = attempt['contract']['profile'] == CUSTOMER_PROFILE
    decimal = attempt['contract']['profile'] == DECIMAL_PROFILE
    expected = {
            'profile': attempt['contract']['profile'],
            'project_id': str(task['project_id']),
            'run_id': str(task['run_id']), 'task_id': str(task['id']),
            'epoch': task['epoch'], 'worker_id': str(task['worker_id']),
            'request_id': str(request['id']), 'intent_id': str(attempt['intent_id']),
            'contract_digest': attempt['contract_digest'],
            'scope_key': attempt['scope_digest'],
            'final_evidence_digest': final['evidence_digest'] if final else None,
            'verifier_image_sha256': IMAGE_SHA256,
            'verifier_program_sha256': (
                (p4_final_verification.DECIMAL_PROGRAM_SHA256 if decimal else
                 p4_final_verification.CUSTOMER_PROGRAM_SHA256 if customer else
                 p4_final_verification.RUNTIME_PROGRAM_SHA256 if runtime else
                 p4_final_verification.PROGRAM_SHA256) if verdict ==
                'VERIFIED_COMMITTED' else (DECIMAL_ABSENT_PROGRAM_SHA256 if decimal else CUSTOMER_ABSENT_PROGRAM_SHA256 if
                                            customer else RUNTIME_ABSENT_PROGRAM_SHA256 if
                                            runtime else ABSENT_PROGRAM_SHA256)),
            'final_rows': (5 if decimal else 2 if customer else 1) if verdict == 'VERIFIED_COMMITTED' else 0,
            'ledger_rows': 1 if verdict == 'VERIFIED_COMMITTED' else 0,
            'read_only': True, 'verdict': verdict,
            'writer_container_name': 'etl-ai-p4-final-' + task['id'].hex,
            'writer_process_state': 'ABSENT', 'automatic_replay': False,
        }
    if verdict == 'VERIFIED_ABSENT':
        expected.update(fence_program_sha256=(DECIMAL_FENCE_PROGRAM_SHA256 if decimal else CUSTOMER_FENCE_PROGRAM_SHA256 if customer
                                               else RUNTIME_FENCE_PROGRAM_SHA256 if runtime
                                               else FENCE_PROGRAM_SHA256),
                        fenced=True)
    return expected


def record_observation(task_id: UUID, evidence: dict):
    """Internal host bridge only; no user API may submit an external verdict."""
    _observer_enabled()
    if (not isinstance(evidence, dict)
            or set(evidence) != (ABSENT_FIELDS if evidence.get('verdict') ==
                                 'VERIFIED_ABSENT' else OBSERVATION_FIELDS)):
        raise DomainError(409, 'P4_OBSERVATION_INVALID', '核對證據格式不正確。')
    with connect() as conn:
        task, request, attempt, final = _basis(conn, task_id)
        expected = _expected(task, request, attempt, final,
                             evidence.get('verdict'))
        if evidence != expected:
            raise DomainError(409, 'P4_OBSERVATION_INVALID',
                              '核對證據與固定發布範圍或外部結果不一致。')
        fingerprint = digest(evidence)
        previous = conn.execute('''SELECT id,evidence_digest,evidence,
            observed_at>now()-interval '5 minutes' fresh
            FROM execution_reconciliation_observations
            WHERE request_id=%s ORDER BY observed_at DESC,id DESC LIMIT 1''',
            (request['id'],)).fetchone()
        if previous and previous['fresh']:
            if previous['evidence_digest'] != fingerprint or previous['evidence'] != evidence:
                raise DomainError(409, 'P4_OBSERVATION_CONFLICT',
                                  '已有不同的有效核對證據，請保留現場。')
            return {'status': expected['verdict'], 'task_status': 'UNKNOWN',
                    'proof_id': str(previous['id']),
                    'evidence_digest': fingerprint, 'automatic_replay': False}
        proof_id = uuid4()
        conn.execute('''INSERT INTO execution_reconciliation_observations
            (id,request_id,project_id,run_id,task_id,intent_id,epoch,worker_id,
             contract_digest,evidence,evidence_digest,verdict)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (proof_id, request['id'], task['project_id'], task['run_id'], task_id,
             attempt['intent_id'], task['epoch'], task['worker_id'],
             attempt['contract_digest'], Jsonb(evidence), fingerprint,
             expected['verdict']))
        emit(conn, None, task['project_id'], 'p4_reconciliation_observed',
             request['id'], {'task_id': str(task_id), 'run_id': str(task['run_id']),
                             'evidence_digest': fingerprint,
                             'external_result': expected['verdict'],
                             'origin': 'trusted_host_observer'},
             recipients=[request['requested_by'], task['created_by']])
        return {'status': expected['verdict'], 'task_status': 'UNKNOWN',
                'proof_id': str(proof_id), 'evidence_digest': fingerprint,
                'automatic_replay': False}


def _task(conn, actor, project_id: UUID, task_id: UUID, *, lock=False):
    row = conn.execute('''SELECT * FROM queue_tasks WHERE project_id=%s AND id=%s'''
                       + (' FOR UPDATE' if lock else ''),
                       (project_id, task_id)).fetchone()
    if not row:
        raise DomainError(404, 'TASK_NOT_FOUND', '找不到工作。')
    authorize_environment(conn, actor, project_id, row['environment_id'], 'execute')
    authorize_data(conn, actor, project_id)
    if row['purpose'] != 'P4_EXECUTION' or row['kind'] != 'HOP':
        raise DomainError(409, 'P4_RECONCILIATION_DENIED',
                          '此工作不屬於試用執行。')
    return row


def access_request(conn, actor, project_id: UUID, task_id: UUID):
    queue.lock_control(conn)
    queue.expire(conn)
    row = _task(conn, actor, project_id, task_id, lock=True)
    if (row['status'] != 'UNKNOWN' or not row['run_id'] or
            not row['worker_id'] or row['epoch'] < 1):
        raise DomainError(409, 'P4_RECONCILIATION_NOT_UNKNOWN',
                          '只有失聯待核對的試用工作可申請人工核對。')
    return row


def request(conn, actor, task, reason: str):
    if conn.execute('SELECT 1 FROM execution_reconciliation_requests WHERE task_id=%s',
                    (task['id'],)).fetchone():
        raise DomainError(409, 'P4_RECONCILIATION_ALREADY_REQUESTED',
                          '此工作已有人工核對請求。')
    run = conn.execute('''SELECT project_id,job_id,revision_id,environment_id
        FROM execution_runs WHERE project_id=%s AND id=%s''',
        (task['project_id'], task['run_id'])).fetchone()
    if (not run or run['job_id'] != task['job_id'] or
            run['revision_id'] != task['revision_id'] or
            run['environment_id'] != task['environment_id']):
        raise DomainError(409, 'P4_RECONCILIATION_SCOPE_CHANGED',
                          '失聯工作與執行範圍不一致。')
    row = conn.execute('''INSERT INTO execution_reconciliation_requests
        (id,project_id,run_id,task_id,epoch,worker_id,requested_by,reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(), task['project_id'], task['run_id'], task['id'], task['epoch'],
         task['worker_id'], actor.id, reason)).fetchone()
    emit(conn, actor.id, task['project_id'], 'p4_reconciliation_requested',
         row['id'], {'run_id': str(task['run_id']), 'task_id': str(task['id']),
                     'epoch': task['epoch'], 'external_result': 'UNKNOWN',
                     'automatic_replay': False},
         recipients=[actor.id, task['created_by']])
    return {'request_id': str(row['id']), 'task_id': str(task['id']),
            'run_id': str(task['run_id']), 'status': 'AWAITING_EXTERNAL_PROOF',
            'task_status': 'UNKNOWN', 'automatic_replay': False}


def confirm_result(conn, actor, task, proof_id: UUID,
                   proof_digest: str, reason: str):
    """Human confirmation under queue lock for an exact trusted proof."""
    current, request, attempt, final = _basis(conn, task['id'])
    proof = conn.execute('''SELECT * FROM execution_reconciliation_observations
        WHERE project_id=%s AND request_id=%s AND id=%s
        AND observed_at>now()-interval '5 minutes' FOR SHARE''',
        (task['project_id'], request['id'], proof_id)).fetchone()
    if (not proof or proof['evidence_digest'] != proof_digest
            or proof['evidence_digest'] != digest(proof['evidence'])
            or proof['task_id'] != current['id']
            or proof['run_id'] != current['run_id']
            or proof['epoch'] != current['epoch']
            or proof['worker_id'] != current['worker_id']
            or proof['intent_id'] != attempt['intent_id']
            or proof['contract_digest'] != attempt['contract_digest']
            or proof['evidence']['final_evidence_digest'] != (
                final['evidence_digest'] if final else None)
            or proof['verdict'] not in {'VERIFIED_COMMITTED', 'VERIFIED_ABSENT'}
            or proof['evidence'] != _expected(
                current, request, attempt, final, proof['verdict'])):
        raise DomainError(409, 'P4_RECONCILIATION_PROOF_REQUIRED',
                          '獨立核對證據缺少、已過期或與目前工作不一致。')
    terminal = ('SUCCEEDED' if proof['verdict'] == 'VERIFIED_COMMITTED'
                else 'FAILED')
    conn.execute('''UPDATE queue_tasks SET status=%s,epoch=epoch+1,
        lease_digest=NULL,finished_at=now(),reconciliation=%s WHERE id=%s''',
        (terminal, reason, task['id']))
    emit(conn, actor.id, task['project_id'], 'p4_reconciliation_committed',
         request['id'], {'run_id': str(task['run_id']),
                         'task_id': str(task['id']),
                         'proof_id': str(proof_id),
                         'proof_digest': proof_digest,
                         'external_result': proof['verdict'],
                         'automatic_replay': False},
         recipients=[actor.id, task['created_by']])
    return {'status': terminal, 'external_result': proof['verdict'],
            'proof_id': str(proof_id), 'proof_digest': proof_digest,
            'automatic_replay': False}


def detail(conn, actor, project_id: UUID, task_id: UUID):
    task = _task(conn, actor, project_id, task_id)
    row = conn.execute('''SELECT id,run_id,task_id,epoch,requested_by,reason,created_at
        FROM execution_reconciliation_requests WHERE project_id=%s AND task_id=%s''',
        (project_id, task_id)).fetchone()
    if not row:
        return {'requested': False, 'task_status': task['status'],
                'automatic_replay': False}
    proof = conn.execute('''SELECT id,evidence_digest,observed_at,verdict,
        observed_at>now()-interval '5 minutes' fresh
        FROM execution_reconciliation_observations
        WHERE project_id=%s AND request_id=%s
        ORDER BY observed_at DESC,id DESC LIMIT 1''',
        (project_id, row['id'])).fetchone()
    return {'requested': True, 'request_id': str(row['id']),
            'run_id': str(row['run_id']), 'task_id': str(row['task_id']),
            'epoch': row['epoch'], 'requested_by': str(row['requested_by']),
            'reason': row['reason'], 'created_at': row['created_at'],
            'status': (proof['verdict'] if proof and proof['fresh']
                       else 'AWAITING_EXTERNAL_PROOF'),
            'proof_id': str(proof['id']) if proof else None,
            'proof_digest': proof['evidence_digest'] if proof else None,
            'proof_observed_at': proof['observed_at'] if proof else None,
            'task_status': task['status'], 'automatic_replay': False}
