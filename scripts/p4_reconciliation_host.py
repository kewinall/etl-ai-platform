"""Re-observe one UNKNOWN committed attempt with a stopped fixed writer.

Only the trusted host can call the internal bridge and run the fixed read-only
verifier. A mismatch keeps UNKNOWN and never sends a terminal command.
"""
import hashlib
import json
import re
import subprocess
from uuid import UUID

import p4_final_ledger
import p4_runtime_schema as runtime_schema
import p4_runtime_secrets as runtime_secrets
import p4_runtime_stage_table as runtime_stage
import p4_runtime_staging as runtime_staging
from p4_runtime_customer_profile import CUSTOMER, DECIMAL, SYNTHETIC
from p4_verifier_probe import IMAGE

RUNTIME_FENCE_DIGEST = '992a2b12f8258b62722c786352ae2e73646cb68e071c5f9619295d033322046e'
RUNTIME_ABSENT_DIGEST = '945560bcc31332e195947da4d7d79c2b965ed5c5ad1349d37f08ec106e082b4c'
RUNTIME_FINAL_DIGEST = '9a20dfb3672e02c23b2cfe46d9b8452751f6128ed91b13d6716063aa41f0b0a2'
CUSTOMER_FENCE_DIGEST = '5c74efa562b0f5243bed8868c9f02a22c3b95a01dcec999d690eb9de84358f62'
CUSTOMER_ABSENT_DIGEST = '7fe44149314d9aa53114fa484054c7a3687a27db7f6eeab06c809822f194f0a1'
CUSTOMER_FINAL_DIGEST = '6b3ec41d47606e3e40d4d338e4968a2fe3c237cede949c1e9bd739041916fd20'
DECIMAL_FENCE_DIGEST = 'c7b7a5d8eff1c1c70a3084aacffae192f82f423eb8c0f26182de9579efa2f21b'
DECIMAL_ABSENT_DIGEST = 'f223bcd32c9e4e5752527b058bac92e3f229b8beb6b2e6bfa95a156b85dca19b'
DECIMAL_FINAL_DIGEST = '52c1e0a1ba572250601d078037269a5dd4a07ebeb07219d2532bc271ac92ebe3'


def _call(bridge, action, task_id, evidence=None):
    command = bridge._command_prefix() + [
        'python', '-m', 'app.p4_reconciliation_bridge', action,
        '--task-id', task_id]
    raw = (json.dumps(evidence, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False) + '\n').encode() if evidence else b''
    if len(raw) > 4096:
        raise RuntimeError('P4 observation oversized')
    result = subprocess.run(command, input=raw, capture_output=True,
                            timeout=30, check=False)
    if result.returncode != 0:
        raise RuntimeError('P4 reconciliation bridge refused ' + action)
    try:
        return json.loads(result.stdout)
    except (UnicodeError, ValueError) as error:
        raise RuntimeError('P4 reconciliation bridge reply malformed') from error


def _writer_absent(name):
    result = subprocess.run(['docker', 'inspect', '--type', 'container', name],
                            capture_output=True, timeout=15, check=False)
    if result.returncode == 0:
        raise RuntimeError('P4 old final writer still exists; stop and remove it')
    if (b'No such object' not in result.stderr
            and b'No such container' not in result.stderr):
        raise RuntimeError('P4 writer process state unavailable')


def _scope(bridge, task_id):
    scope = _call(bridge, 'scope', task_id)
    required = {'profile', 'project_id', 'run_id', 'task_id', 'epoch',
                'worker_id', 'request_id', 'intent_id', 'contract_digest',
                'scope_key', 'final_evidence_digest', 'staging_schema'}
    if (set(scope) != required or scope['task_id'] != task_id
            or not isinstance(scope['profile'], str)
            or scope['profile'] not in {SYNTHETIC, CUSTOMER, DECIMAL}
            or not isinstance(scope['staging_schema'], str)
            or p4_final_ledger.destination_for(
                scope['staging_schema'], scope['profile']) is None
            or any(not re.fullmatch(r'[0-9a-f]{64}', scope[key])
                   for key in ('contract_digest', 'scope_key'))
            or (scope['final_evidence_digest'] is not None
                and not re.fullmatch(r'[0-9a-f]{64}', scope['final_evidence_digest']))):
        raise RuntimeError('P4 reconciliation scope invalid')
    return ({key: value for key, value in scope.items()
             if key != 'staging_schema'}, scope['staging_schema'])


def _runtime_gate(network):
    runtime_stage._lab_gate()
    runtime_staging._network(network)
    runtime_schema.verify_grants(runtime_schema.expected_stage_tables())


def observe_committed(bridge, task_id, network, verifier_password):
    """Return an immutable proof only when a fresh, real verifier says committed."""
    if not isinstance(task_id, str) or str(UUID(task_id)) != task_id:
        raise RuntimeError('P4 task identity invalid')
    scope, stage = _scope(bridge, task_id)
    runtime = stage == 'etl_ai_p4_stage'
    customer = scope['profile'] == CUSTOMER
    decimal = scope['profile'] == DECIMAL
    if runtime:
        _runtime_gate(network)
    name = p4_final_ledger.writer_container_name(task_id)
    _writer_absent(name)
    source_name = ('P4DecimalFinalVerifier.java' if decimal else 'P4CustomerFinalVerifier.java' if customer else
                   'P4RuntimeFinalVerifier.java' if runtime else 'P4FinalVerifier.java')
    program_digest = (DECIMAL_FINAL_DIGEST if decimal else CUSTOMER_FINAL_DIGEST if customer else
                      RUNTIME_FINAL_DIGEST if runtime else p4_final_ledger.VERIFIER_DIGEST)
    source = p4_final_ledger._fixed_source(source_name, program_digest)
    password = runtime_secrets.read('verifier') if runtime else verifier_password()
    try:
        result = p4_final_ledger._java(
            network, name + '-verify', source,
            [scope['run_id'], scope['scope_key']], 'verifier', password)
    finally:
        password = b''
    _writer_absent(name)
    if result != {'status': 'VERIFIED_COMMITTED',
                  'final_rows': 5 if decimal else 2 if customer else 1,
                  'ledger_rows': 1, 'read_only': True}:
        raise RuntimeError('P4 final/ledger absent or inconsistent; retain UNKNOWN')
    evidence = {**scope,
                'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
                'verifier_program_sha256': program_digest,
                'final_rows': result['final_rows'],
                'ledger_rows': result['ledger_rows'],
                'read_only': result['read_only'],
                'verdict': 'VERIFIED_COMMITTED',
                'writer_container_name': name,
                'writer_process_state': 'ABSENT',
                'automatic_replay': False}
    recorded = _call(bridge, 'observe', task_id, evidence)
    fingerprint = hashlib.sha256(json.dumps(
        evidence, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    if (set(recorded) != {'status', 'task_status', 'proof_id',
                          'evidence_digest', 'automatic_replay'}
            or recorded['status'] != 'VERIFIED_COMMITTED'
            or recorded['task_status'] != 'UNKNOWN'
            or str(UUID(recorded['proof_id'])) != recorded['proof_id']
            or recorded['evidence_digest'] != fingerprint
            or recorded['automatic_replay'] is not False):
        raise RuntimeError('P4 observation receipt mismatch')
    return recorded


def observe_absent(bridge, task_id, network, fence_password,
                   verifier_password):
    """Fence the exact old Run before accepting a read-only zero-row proof."""
    if not isinstance(task_id, str) or str(UUID(task_id)) != task_id:
        raise RuntimeError('P4 task identity invalid')
    scope, stage = _scope(bridge, task_id)
    runtime = stage == 'etl_ai_p4_stage'
    customer = scope['profile'] == CUSTOMER
    decimal = scope['profile'] == DECIMAL
    if runtime:
        _runtime_gate(network)
    name = p4_final_ledger.writer_container_name(task_id)
    _writer_absent(name)
    fence_name = ('P4DecimalRunFence.java' if decimal else 'P4CustomerRunFence.java' if customer else
                  'P4RuntimeRunFence.java' if runtime else 'P4RunFence.java')
    fence_digest = (DECIMAL_FENCE_DIGEST if decimal else CUSTOMER_FENCE_DIGEST if customer else
                    RUNTIME_FENCE_DIGEST if runtime else p4_final_ledger.FENCE_DIGEST)
    source = p4_final_ledger._fixed_source(fence_name, fence_digest)
    password = runtime_secrets.read('fencer') if runtime else fence_password()
    try:
        fenced = p4_final_ledger._java(
            network, name + '-fence', source,
            [scope['run_id'], scope['scope_key'], task_id],
            'fencer' if runtime else 'runner', password)
    finally:
        password = b''
    _writer_absent(name)
    if fenced not in ({'status': 'FENCE_COMMITTED'},
                      {'status': 'ALREADY_FENCED'}):
        raise RuntimeError('P4 external fence not committed; retain UNKNOWN')
    absent_name = ('P4DecimalAbsentVerifier.java' if decimal else 'P4CustomerAbsentVerifier.java' if customer else
                   'P4RuntimeAbsentVerifier.java' if runtime else 'P4AbsentVerifier.java')
    absent_digest = (DECIMAL_ABSENT_DIGEST if decimal else CUSTOMER_ABSENT_DIGEST if customer else
                     RUNTIME_ABSENT_DIGEST if runtime else p4_final_ledger.ABSENT_DIGEST)
    source = p4_final_ledger._fixed_source(absent_name, absent_digest)
    password = runtime_secrets.read('verifier') if runtime else verifier_password()
    try:
        result = p4_final_ledger._java(
            network, name + '-absent-verify', source,
            [scope['run_id'], scope['scope_key'], task_id],
            'verifier', password)
    finally:
        password = b''
    _writer_absent(name)
    if result != {'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                  'ledger_rows': 0, 'fenced': True, 'read_only': True}:
        raise RuntimeError('P4 fenced absence oracle mismatch; retain UNKNOWN')
    evidence = {**scope,
                'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
                'verifier_program_sha256': absent_digest,
                'fence_program_sha256': fence_digest,
                'fenced': True,
                'final_rows': 0, 'ledger_rows': 0, 'read_only': True,
                'verdict': 'VERIFIED_ABSENT',
                'writer_container_name': name,
                'writer_process_state': 'ABSENT',
                'automatic_replay': False}
    recorded = _call(bridge, 'observe', task_id, evidence)
    fingerprint = hashlib.sha256(json.dumps(
        evidence, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    if (set(recorded) != {'status', 'task_status', 'proof_id',
                          'evidence_digest', 'automatic_replay'}
            or recorded['status'] != 'VERIFIED_ABSENT'
            or recorded['task_status'] != 'UNKNOWN'
            or str(UUID(recorded['proof_id'])) != recorded['proof_id']
            or recorded['evidence_digest'] != fingerprint
            or recorded['automatic_replay'] is not False):
        raise RuntimeError('P4 fenced absence receipt mismatch')
    return recorded
