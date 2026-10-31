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
from p4_verifier_probe import IMAGE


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


def observe_committed(bridge, task_id, network, verifier_password):
    """Return an immutable proof only when a fresh, real verifier says committed."""
    if not isinstance(task_id, str) or str(UUID(task_id)) != task_id:
        raise RuntimeError('P4 task identity invalid')
    scope = _call(bridge, 'scope', task_id)
    required = {'profile', 'project_id', 'run_id', 'task_id', 'epoch',
                'worker_id', 'request_id', 'intent_id', 'contract_digest',
                'scope_key', 'final_evidence_digest'}
    if (set(scope) != required or scope['task_id'] != task_id
            or scope['profile'] != 'P4_RUN_SYNTHETIC_V1'
            or any(not re.fullmatch(r'[0-9a-f]{64}', scope[key])
                   for key in ('contract_digest', 'scope_key'))
            or (scope['final_evidence_digest'] is not None
                and not re.fullmatch(r'[0-9a-f]{64}', scope['final_evidence_digest']))):
        raise RuntimeError('P4 reconciliation scope invalid')
    name = p4_final_ledger.writer_container_name(task_id)
    _writer_absent(name)
    source = p4_final_ledger._fixed_source(
        'P4FinalVerifier.java', p4_final_ledger.VERIFIER_DIGEST)
    password = verifier_password()
    try:
        result = p4_final_ledger._java(
            network, name + '-verify', source,
            [scope['run_id'], scope['scope_key']], 'verifier', password)
    finally:
        password = b''
    _writer_absent(name)
    if result != {'status': 'VERIFIED_COMMITTED', 'final_rows': 1,
                  'ledger_rows': 1, 'read_only': True}:
        raise RuntimeError('P4 final/ledger absent or inconsistent; retain UNKNOWN')
    evidence = {**scope,
                'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
                'verifier_program_sha256': p4_final_ledger.VERIFIER_DIGEST,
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
    scope = _call(bridge, 'scope', task_id)
    required = {'profile', 'project_id', 'run_id', 'task_id', 'epoch',
                'worker_id', 'request_id', 'intent_id', 'contract_digest',
                'scope_key', 'final_evidence_digest'}
    if (set(scope) != required or scope['task_id'] != task_id
            or scope['profile'] != 'P4_RUN_SYNTHETIC_V1'
            or any(not re.fullmatch(r'[0-9a-f]{64}', scope[key])
                   for key in ('contract_digest', 'scope_key'))
            or (scope['final_evidence_digest'] is not None
                and not re.fullmatch(r'[0-9a-f]{64}', scope['final_evidence_digest']))):
        raise RuntimeError('P4 reconciliation scope invalid')
    name = p4_final_ledger.writer_container_name(task_id)
    _writer_absent(name)
    source = p4_final_ledger._fixed_source(
        'P4RunFence.java', p4_final_ledger.FENCE_DIGEST)
    password = fence_password()
    try:
        fenced = p4_final_ledger._java(
            network, name + '-fence', source,
            [scope['run_id'], scope['scope_key'], task_id],
            'runner', password)
    finally:
        password = b''
    _writer_absent(name)
    if fenced not in ({'status': 'FENCE_COMMITTED'},
                      {'status': 'ALREADY_FENCED'}):
        raise RuntimeError('P4 external fence not committed; retain UNKNOWN')
    source = p4_final_ledger._fixed_source(
        'P4AbsentVerifier.java', p4_final_ledger.ABSENT_DIGEST)
    password = verifier_password()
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
                'verifier_program_sha256': p4_final_ledger.ABSENT_DIGEST,
                'fence_program_sha256': p4_final_ledger.FENCE_DIGEST,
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
