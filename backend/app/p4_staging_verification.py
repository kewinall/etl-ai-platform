"""Record one scoped read-only staging observation; final result stays UNKNOWN."""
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

PROFILE = 'P4_RUN_SYNTHETIC_V1'
CUSTOMER_PROFILE = 'P4_RUN_CUSTOMER_COUNT_V1'
DECIMAL_PROFILE = 'P4_RUN_P0_DECIMAL_V1'
ZERO_PROFILE = 'P4_RUN_P0_DECIMAL_ZERO_V1'
ZERO_SOURCE_SHA = '97258ae4b9351525ae63f10a0482c4991fea0d4fa8b95e1d137b4fae65076dc8'
IMAGE_SHA256 = '4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4'
PROGRAM_SHA256 = '69830e5a05a44ca8e9946d6ff7fa138d1103c684d6ab0b94aecbc124e86312ca'
RUNTIME_PROGRAM_SHA256 = 'fa87c736b3a61594c7c0df2ee7f8cc9709c3fefb7722303def97e9c205b2ae5a'
CUSTOMER_PROGRAM_SHA256 = '98c1ace6c2db46bfbf74cc4b13373626249cfe6e0fd97c2bf31025f0f22ce3b7'
DECIMAL_PROGRAM_SHA256 = 'ae4ac3032b160d5117881c0f16045a96bb100d86dc21530fb364c59bc9a871bb'
ZERO_PROGRAM_SHA256 = '73fbb590ad04468b76b93f0458d75b01b103b4c8a2d7f75aab4a89f4e7b9b6e8'
CUSTOMER_SOURCE_SHA = frozenset({
    '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
})
DECIMAL_SOURCE_SHA = frozenset({
    'bd17ab22f8effe5254b6b888ef8d42a489d447e03c448b8c6f11a6905a74cad4',
    'b15e9aa6465f5925ecb0cc00d8553dc01813621ccd8693d2d5797fbf05c12384',
})
VERIFIERS = {
    'etl_ai_p4_trial': {PROFILE: ('etl_ai_p0_verifier', PROGRAM_SHA256)},
    'etl_ai_p4_stage': {
        PROFILE: ('etl_ai_trial_verifier', RUNTIME_PROGRAM_SHA256),
        CUSTOMER_PROFILE: ('etl_ai_trial_verifier', CUSTOMER_PROGRAM_SHA256),
        DECIMAL_PROFILE: ('etl_ai_trial_verifier', DECIMAL_PROGRAM_SHA256),
        ZERO_PROFILE: ('etl_ai_trial_verifier', ZERO_PROGRAM_SHA256),
    },
}
FIELDS = frozenset({
    'profile', 'run_id', 'task_id', 'epoch', 'intent_id',
    'staging_manifest_digest', 'bound_hpl_sha256', 'staging_table',
    'hop_output_rows', 'verifier_rows', 'value_oracle', 'read_only',
    'final_write', 'verifier_role', 'verifier_image_sha256',
    'verifier_program_sha256',
})


def _reject(code, message):
    raise DomainError(409, code, message)


def validate(evidence, task_id, epoch, staging_schema=None):
    """Accept a fixed oracle, then bind its identity to the sealed stage schema."""
    if not isinstance(evidence, dict) or set(evidence) != FIELDS:
        _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對證據格式不正確。')
    if not isinstance(evidence['profile'], str):
        _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對 profile 不正確。')
    matching = any(
        entry.get(evidence['profile']) == (
            evidence['verifier_role'], evidence['verifier_program_sha256'])
        for entry in VERIFIERS.values())
    if (not matching or
            evidence['verifier_image_sha256'] != IMAGE_SHA256 or
            evidence['value_oracle'] != 'PASS' or
            evidence['read_only'] is not True or
            evidence['final_write'] is not False or
            evidence['task_id'] != str(task_id) or
            type(evidence['epoch']) is not int or evidence['epoch'] != epoch or
            type(evidence['hop_output_rows']) is not int or
            type(evidence['verifier_rows']) is not int or
            evidence['hop_output_rows'] < 0 or
            evidence['hop_output_rows'] != evidence['verifier_rows'] or
            (evidence['profile'] == CUSTOMER_PROFILE and
             evidence['verifier_rows'] != 2) or
            (evidence['profile'] == DECIMAL_PROFILE and
             evidence['verifier_rows'] != 5) or
            (evidence['profile'] == ZERO_PROFILE and
             evidence['verifier_rows'] != 0)):
        _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對證據與工作不一致。')
    for key in ('run_id', 'intent_id'):
        try:
            if str(UUID(evidence[key])) != evidence[key]:
                raise ValueError('noncanonical UUID')
        except (TypeError, AttributeError, ValueError):
            _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對識別不正確。')
    for key in ('staging_manifest_digest', 'bound_hpl_sha256'):
        if not isinstance(evidence[key], str) or not re.fullmatch(r'[0-9a-f]{64}', evidence[key]):
            _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對摘要不正確。')
    if (not isinstance(evidence['staging_table'], str) or
            evidence['staging_table'] != 'stg_' + UUID(evidence['run_id']).hex):
        _reject('P4_VERIFIER_EVIDENCE_INVALID', 'staging 目的地不一致。')
    if (staging_schema is not None and
            (staging_schema not in VERIFIERS or
             (evidence['verifier_role'], evidence['verifier_program_sha256']) !=
             VERIFIERS[staging_schema].get(evidence['profile']))):
        _reject('P4_VERIFIER_EVIDENCE_INVALID', '獨立核對身分與 staging 目的地不一致。')
    return evidence


def _profile_matches_manifest(evidence, manifest, stage_schema=None):
    target = manifest.get('target_spec')
    if not isinstance(target, dict):
        return False
    customer = (target.get('schema_name'), target.get('table_name')) == (
        'etl_ai_p4_customer', 'region_counts')
    if manifest.get('target_digest') != digest(target):
        return False
    if evidence['profile'] in {DECIMAL_PROFILE, ZERO_PROFILE}:
        fields = target.get('fields')
        bindings = manifest.get('source_bindings')
        return (stage_schema == 'etl_ai_p4_stage'
                and (target.get('schema_name'), target.get('table_name')) ==
                ('etl_ai_p4_decimal', 'raw_rows')
                and target.get('connection_ref') == 'aiserver_trial'
                and target.get('mode') == 'APPEND'
                and target.get('error_policy') == 'REJECT_BATCH'
                and isinstance(fields, list) and len(fields) == 4
                and all(isinstance(field, dict) for field in fields)
                and [(field.get('name'), field.get('type'))
                     for field in fields] == [
                         ('row_id', 'STRING'), ('group_id', 'STRING'),
                         ('amount', 'DECIMAL'), ('quantity', 'INT64')]
                and [field.get('nullable') for field in fields] ==
                [False, True, True, False]
                and fields[2].get('precision') == 18
                and fields[2].get('scale') == 2
                and isinstance(bindings, list) and len(bindings) == 1
                and isinstance(bindings[0], dict)
                and (bindings[0].get('source_row_count'),
                     bindings[0].get('source_sha256')) in (
                     {(5, sha) for sha in DECIMAL_SOURCE_SHA}
                     if evidence['profile'] == DECIMAL_PROFILE else
                     {(0, ZERO_SOURCE_SHA)}))
    if evidence['profile'] != CUSTOMER_PROFILE:
        return (not customer and (stage_schema != 'etl_ai_p4_stage' or
                (target.get('schema_name'), target.get('table_name')) ==
                ('etl_ai_p4_synthetic', 'copied')))
    fields = target.get('fields')
    bindings = manifest.get('source_bindings')
    return (customer and target.get('connection_ref') == 'aiserver_trial'
            and target.get('mode') == 'APPEND'
            and target.get('error_policy') == 'REJECT_BATCH'
            and isinstance(fields, list) and len(fields) == 2
            and all(isinstance(field, dict) for field in fields)
            and [(field.get('name'), field.get('type'))
                 for field in fields] == [
                     ('region', 'STRING'), ('n_customers', 'INT64')]
            and all(field.get('nullable') is False for field in fields)
            and isinstance(bindings, list) and len(bindings) == 1
            and isinstance(bindings[0], dict)
            and bindings[0].get('source_row_count') == 5
            and bindings[0].get('source_sha256') in CUSTOMER_SOURCE_SHA)


def record(task_id: UUID, worker_id: UUID, epoch: int, lease_token: str,
           evidence: dict):
    if os.environ.get('ETL_AI_P4_STAGE_RECEIPT') != 'enabled':
        _reject('CAPABILITY_NOT_READY', 'P4 獨立核對收據尚未開放。')
    if (not isinstance(task_id, UUID) or not isinstance(worker_id, UUID)
            or type(epoch) is not int or epoch < 1 or not isinstance(lease_token, str)
            or not 32 <= len(lease_token) <= 256):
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
        row = conn.execute('''SELECT w.id intent_id,w.run_id,w.task_id,w.epoch,w.worker_id,
                w.project_id,a.staging_manifest,a.staging_manifest_digest,a.bound_hpl_sha256,
                p.snapshot->>'staging_schema' plan_stage_schema,g.state grant_state
            FROM execution_write_intents w
            JOIN execution_staging_attempts a ON a.intent_id=w.id
                AND a.project_id=w.project_id AND a.run_id=w.run_id
            JOIN execution_publication_plans p ON p.intent_id=w.id
                AND p.project_id=w.project_id AND p.run_id=w.run_id
            JOIN execution_grants g ON g.run_id=w.run_id
            WHERE w.project_id=%s AND w.task_id=%s AND w.epoch=%s AND w.worker_id=%s
            FOR SHARE OF w,a,g''',
            (task['project_id'], task_id, epoch, worker_id)).fetchone()
        if (not row or row['run_id'] != task['run_id'] or row['grant_state'] != 'CONSUMED'
                or row['intent_id'] != UUID(evidence['intent_id'])
                or row['run_id'] != UUID(evidence['run_id'])
                or row['staging_manifest_digest'] != evidence['staging_manifest_digest']
                or row['bound_hpl_sha256'] != evidence['bound_hpl_sha256']):
            _reject('P4_VERIFIER_SCOPE_CHANGED', '獨立核對與原 Run 嘗試不一致。')
        manifest = row['staging_manifest']
        if (manifest.get('manifest_digest') != row['staging_manifest_digest'] or
                digest({key: value for key, value in manifest.items()
                        if key != 'manifest_digest'}) != row['staging_manifest_digest'] or
                manifest.get('bound_hpl_sha256') != row['bound_hpl_sha256'] or
                manifest.get('staging_table') != evidence['staging_table'] or
                manifest.get('staging_schema') != row['plan_stage_schema'] or
                manifest.get('staging_only') is not True or
                manifest.get('final_write_authorized') is not False or
                not _profile_matches_manifest(evidence, manifest,
                                              row['plan_stage_schema'])):
            _reject('P4_VERIFIER_SCOPE_CHANGED', 'staging 綁定內容已改變。')
        validate(evidence, task_id, epoch, row['plan_stage_schema'])
        if conn.execute('SELECT 1 FROM execution_staging_verifications WHERE intent_id=%s',
                        (row['intent_id'],)).fetchone():
            _reject('P4_VERIFICATION_ALREADY_RECORDED', '本次獨立核對已記錄。')
        fingerprint = digest(evidence)
        try:
            conn.execute('''INSERT INTO execution_staging_verifications
                (intent_id,project_id,run_id,task_id,epoch,worker_id,
                 staging_manifest_digest,bound_hpl_sha256,verifier_profile,
                 verifier_image_sha256,verifier_program_sha256,hop_output_rows,
                 verifier_rows,verdict,evidence,evidence_digest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PASS',%s,%s)''',
                (row['intent_id'], task['project_id'], row['run_id'], task_id,
                 epoch, worker_id, row['staging_manifest_digest'],
                 row['bound_hpl_sha256'], evidence['profile'], IMAGE_SHA256,
                 evidence['verifier_program_sha256'],
                 evidence['hop_output_rows'], evidence['verifier_rows'],
                 Jsonb(evidence), fingerprint))
        except UniqueViolation:
            _reject('P4_VERIFICATION_ALREADY_RECORDED', '本次獨立核對已記錄。')
        emit(conn, task['created_by'], task['project_id'], 'p4_staging_verified',
             row['intent_id'], {'run_id': str(row['run_id']), 'task_id': str(task_id),
                                'epoch': epoch, 'evidence_digest': fingerprint,
                                'external_result': 'UNKNOWN'},
             recipients=[task['created_by']])
        return {'status': 'STAGING_VERIFIED', 'run_id': str(row['run_id']),
                'task_id': str(task_id), 'epoch': epoch,
                'evidence_digest': fingerprint, 'external_result': 'UNKNOWN',
                'final_write': False}
