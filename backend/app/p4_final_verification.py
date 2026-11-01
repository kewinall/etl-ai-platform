"""Commit one immutable independent final/ledger observation for a P4 attempt."""
import os
import re
import secrets
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.identity import token_digest
from app.p4_publication_contract import _uuid, destination_for
from app.p4_staging_verification import (
    CUSTOMER_PROFILE,
    DECIMAL_PROFILE,
    IMAGE_SHA256,
    PROFILE,
)

PROGRAM_SHA256 = '6a51f495dc314849b272feb9476d6c0334819cb4ea00c2a253d0c7c08f60b97b'
RUNTIME_PROGRAM_SHA256 = '9a20dfb3672e02c23b2cfe46d9b8452751f6128ed91b13d6716063aa41f0b0a2'
CUSTOMER_PROGRAM_SHA256 = '6b3ec41d47606e3e40d4d338e4968a2fe3c237cede949c1e9bd739041916fd20'
DECIMAL_PROGRAM_SHA256 = '52c1e0a1ba572250601d078037269a5dd4a07ebeb07219d2532bc271ac92ebe3'
VERIFIERS = {
    (PROFILE, 'synthetic'): ('etl_ai_p0_verifier', PROGRAM_SHA256),
    (PROFILE, 'etl_ai_p4_synthetic'): ('etl_ai_trial_verifier', RUNTIME_PROGRAM_SHA256),
    (CUSTOMER_PROFILE, 'etl_ai_p4_customer'): (
        'etl_ai_trial_verifier', CUSTOMER_PROGRAM_SHA256),
    (DECIMAL_PROFILE, 'etl_ai_p4_decimal'): (
        'etl_ai_trial_verifier', DECIMAL_PROGRAM_SHA256),
}
FIELDS = frozenset({
    'profile', 'project_id', 'run_id', 'task_id', 'epoch', 'intent_id',
    'contract_digest', 'staging_evidence_digest', 'batch_key', 'scope_key',
    'target_schema', 'target_table', 'expected_rows', 'final_rows',
    'ledger_rows', 'verdict', 'read_only', 'verifier_role',
    'verifier_image_sha256', 'verifier_program_sha256', 'writer_ack',
    'external_result', 'automatic_replay',
})


def _reject(code, message):
    raise DomainError(409, code, message)


def validate(evidence, task_id, epoch):
    if not isinstance(evidence, dict) or set(evidence) != FIELDS:
        _reject('P4_FINAL_EVIDENCE_INVALID', 'final 核對證據格式不正確。')
    profile = evidence['profile']
    if not isinstance(profile, str) or not isinstance(evidence['target_schema'], str):
        _reject('P4_FINAL_EVIDENCE_INVALID', 'final 核對目的地不正確。')
    target = (profile, evidence['target_schema'])
    expected_rows = 5 if profile == DECIMAL_PROFILE else 2 if profile == CUSTOMER_PROFILE else 1
    expected_table = ('raw_rows' if profile == DECIMAL_PROFILE else
                      'region_counts' if profile == CUSTOMER_PROFILE else 'copied')
    if (target not in VERIFIERS
            or not all(_uuid(evidence[key]) for key in
                       ('project_id', 'run_id', 'task_id', 'intent_id'))
            or evidence['task_id'] != str(task_id)
            or type(evidence['epoch']) is not int or evidence['epoch'] != epoch
            or not isinstance(evidence['target_schema'], str)
            or evidence['target_table'] != expected_table
            or evidence['batch_key'] != evidence['run_id']
            or type(evidence['expected_rows']) is not int
            or evidence['expected_rows'] != expected_rows
            or type(evidence['final_rows']) is not int
            or evidence['final_rows'] != expected_rows
            or type(evidence['ledger_rows']) is not int
            or evidence['ledger_rows'] != 1
            or evidence['verdict'] != 'PASS'
            or evidence['read_only'] is not True
            or (evidence['verifier_role'], evidence['verifier_program_sha256']) !=
            VERIFIERS[target]
            or evidence['verifier_image_sha256'] != IMAGE_SHA256
            or evidence['writer_ack'] not in {'COMMIT_ACKNOWLEDGED', 'UNKNOWN'}
            or evidence['external_result'] != 'UNKNOWN'
            or evidence['automatic_replay'] is not False):
        _reject('P4_FINAL_EVIDENCE_INVALID', 'final 核對證據與固定目標不一致。')
    for key in ('contract_digest', 'staging_evidence_digest', 'scope_key'):
        if (not isinstance(evidence[key], str)
                or not re.fullmatch(r'[0-9a-f]{64}', evidence[key])):
            _reject('P4_FINAL_EVIDENCE_INVALID', 'final 核對摘要不正確。')
    return evidence


def record(task_id: UUID, worker_id: UUID, epoch: int, lease_token: str,
           evidence: dict):
    if os.environ.get('ETL_AI_P4_FINAL_RECEIPT') != 'enabled':
        _reject('CAPABILITY_NOT_READY', 'P4 final 核對收據尚未開放。')
    if (not isinstance(task_id, UUID) or not isinstance(worker_id, UUID)
            or type(epoch) is not int or epoch < 1
            or not isinstance(lease_token, str)
            or not 32 <= len(lease_token) <= 256
            or '\r' in lease_token or '\n' in lease_token):
        _reject('WORKER_FENCED', '工作租約無效。')
    evidence = validate(evidence, task_id, epoch)
    with connect() as conn:
        control = conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
        if not control or control['paused']:
            _reject('EXECUTION_PAUSED', '平台目前暫停執行。')
        task = conn.execute('''SELECT *,heartbeat_at>now()-interval '20 seconds' fresh
            FROM queue_tasks WHERE id=%s FOR UPDATE''', (task_id,)).fetchone()
        if (not task or task['status'] != 'RUNNING' or task['kind'] != 'HOP'
                or task['purpose'] != 'P4_EXECUTION' or task['worker_id'] != worker_id
                or task['epoch'] != epoch or not task['fresh'] or not task['lease_digest']
                or not secrets.compare_digest(task['lease_digest'], token_digest(lease_token))):
            _reject('WORKER_FENCED', '工作已失聯或租約不符。')
        attempt = conn.execute('''SELECT * FROM execution_publication_attempts
            WHERE project_id=%s AND task_id=%s AND epoch=%s AND worker_id=%s
            FOR SHARE''', (task['project_id'], task_id, epoch, worker_id)).fetchone()
        if (not attempt or attempt['run_id'] != task['run_id']
                or str(attempt['project_id']) != evidence['project_id']
                or str(attempt['run_id']) != evidence['run_id']
                or str(attempt['intent_id']) != evidence['intent_id']
                or attempt['contract_digest'] != digest(attempt['contract'])
                or attempt['contract_digest'] != evidence['contract_digest']
                or attempt['scope_digest'] != evidence['scope_key']
                or attempt['contract']['staging_evidence_digest'] !=
                evidence['staging_evidence_digest']
                or attempt['contract']['batch_key'] != evidence['batch_key']
                or attempt['contract']['expected_rows'] != evidence['expected_rows']
                or attempt['contract']['target_schema'] != evidence['target_schema']
                or attempt['contract']['target_table'] != evidence['target_table']
                or attempt['contract']['profile'] != evidence['profile']
                or destination_for(attempt['contract'].get('staging_schema'),
                                   evidence['profile']) !=
                (evidence['target_schema'], evidence['target_table'])):
            _reject('P4_FINAL_SCOPE_CHANGED', 'final 核對與一次性發布範圍不一致。')
        if conn.execute('''SELECT 1 FROM execution_final_verifications
            WHERE intent_id=%s''', (attempt['intent_id'],)).fetchone():
            _reject('P4_FINAL_ALREADY_RECORDED', 'final 核對已記錄。')
        fingerprint = digest(evidence)
        try:
            conn.execute('''INSERT INTO execution_final_verifications
                (intent_id,project_id,run_id,task_id,epoch,worker_id,
                 contract_digest,verifier_profile,verifier_image_sha256,
                 verifier_program_sha256,final_rows,ledger_rows,writer_ack,
                 verdict,evidence,evidence_digest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PASS',%s,%s)''',
                (attempt['intent_id'], task['project_id'], task['run_id'], task_id,
                 epoch, worker_id, attempt['contract_digest'], evidence['profile'],
                 IMAGE_SHA256, evidence['verifier_program_sha256'], evidence['final_rows'],
                 evidence['ledger_rows'], evidence['writer_ack'],
                 Jsonb(evidence), fingerprint))
        except UniqueViolation:
            _reject('P4_FINAL_ALREADY_RECORDED', 'final 核對已記錄。')
        emit(conn, task['created_by'], task['project_id'], 'p4_final_verified',
             attempt['intent_id'], {'run_id': str(task['run_id']),
                                    'task_id': str(task_id), 'epoch': epoch,
                                    'evidence_digest': fingerprint,
                                    'external_result': 'UNKNOWN'},
             recipients=[task['created_by']])
        return {'status': 'FINAL_VERIFIED', 'run_id': str(task['run_id']),
                'task_id': str(task_id), 'epoch': epoch,
                'evidence_digest': fingerprint, 'external_result': 'UNKNOWN',
                'automatic_replay': False}
