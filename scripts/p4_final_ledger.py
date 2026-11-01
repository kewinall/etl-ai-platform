"""Fixed synthetic-only Vertica final/ledger boundary for a reserved P4 Run."""
import hashlib
import json
import re
import subprocess
from pathlib import Path
from uuid import UUID

from p4_runtime_customer_profile import CUSTOMER, DECIMAL, SYNTHETIC
from p4_verifier_probe import IMAGE

ROOT = Path(__file__).resolve().parents[1]
WRITER_DIGEST = '6994739f07dfe045410163ef72128c9cccc671c6488ff8ad517bff90de8c0c23'
VERIFIER_DIGEST = '6a51f495dc314849b272feb9476d6c0334819cb4ea00c2a253d0c7c08f60b97b'
FENCE_DIGEST = '7f6c38f9e7fbab54cd9013c0597bc9c503bb79f88257f045ea26e1bca1accd03'
ABSENT_DIGEST = 'b3c9cf3473dad1f74f25fe0dd00a0f55751e420b21a501f46050de951b4f2285'
DESTINATIONS = {
    'etl_ai_p4_trial': ('synthetic', 'copied'),
    'etl_ai_p4_stage': ('etl_ai_p4_synthetic', 'copied'),
}
CUSTOMER_DESTINATION = ('etl_ai_p4_customer', 'region_counts')
DECIMAL_DESTINATION = ('etl_ai_p4_decimal', 'raw_rows')


def destination_for(stage, profile):
    if stage == 'etl_ai_p4_stage' and profile == CUSTOMER:
        return CUSTOMER_DESTINATION
    if stage == 'etl_ai_p4_stage' and profile == DECIMAL:
        return DECIMAL_DESTINATION
    return DESTINATIONS.get(stage) if profile == SYNTHETIC else None


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def validate(scope, reservation, *, expected_stage='etl_ai_p4_trial'):
    """Accept only fixed synthetic or customer contract and host identities."""
    if not isinstance(scope, dict) or not isinstance(reservation, dict):
        raise TypeError('P4 publication reservation malformed')
    if expected_stage not in DESTINATIONS:
        raise RuntimeError('P4 publication destination invalid')
    contract = reservation.get('contract')
    if not isinstance(contract, dict):
        raise TypeError('P4 publication contract unavailable')
    encoded = json.dumps(contract, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False, allow_nan=False).encode()
    if (reservation.get('status') != 'PUBLICATION_ATTEMPT_RESERVED'
            or reservation.get('final_write') is not False
            or reservation.get('automatic_replay') is not False
            or reservation.get('external_result') != 'UNKNOWN'
            or reservation.get('contract_digest') != hashlib.sha256(encoded).hexdigest()
            or set(contract) != {
                'profile', 'project_id', 'run_id', 'intent_id', 'task_id', 'epoch',
                'staging_schema', 'staging_table', 'target_schema', 'target_table',
                'batch_key', 'scope_key', 'expected_rows',
                'staging_evidence_digest', 'publication_plan_digest'}
            or destination_for(expected_stage, contract['profile']) is None
            or not all(_uuid(contract[key]) for key in
                       ('project_id', 'run_id', 'intent_id', 'task_id'))
            or contract['run_id'] != scope.get('run_id')
            or contract['task_id'] != scope.get('task_id')
            or contract['epoch'] != scope.get('epoch')
            or type(contract['epoch']) is not int
            or contract['run_id'] != reservation.get('run_id')
            or contract['task_id'] != reservation.get('task_id')
            or contract['epoch'] != reservation.get('epoch')
            or contract['intent_id'] != reservation.get('intent_id')
            or contract['scope_key'] != reservation.get('scope_digest')
            or contract['batch_key'] != contract['run_id']
            or type(contract['expected_rows']) is not int
            or contract['expected_rows'] != (
                5 if contract['profile'] == DECIMAL else
                2 if contract['profile'] == CUSTOMER else 1)
            or contract['staging_schema'] != expected_stage
            or contract['staging_schema'] != scope.get('staging_schema', expected_stage)
            or contract['staging_table'] != 'stg_' + UUID(contract['run_id']).hex
            or contract['staging_table'] != scope.get('staging_table')
            or contract['staging_evidence_digest'] !=
            scope.get('staging_evidence_digest')
            or (contract['target_schema'], contract['target_table']) !=
            destination_for(expected_stage, contract['profile'])
            or not re.fullmatch(r'[0-9a-f]{64}', contract['scope_key'])
            or not re.fullmatch(r'[0-9a-f]{64}',
                                contract['staging_evidence_digest'])
            or not re.fullmatch(r'[0-9a-f]{64}',
                                contract['publication_plan_digest'])):
        raise RuntimeError('P4 publication contract out of fixed scope')
    return contract


def _fixed_source(name, expected):
    path = ROOT / 'scripts' / name
    if (not path.is_file() or path.is_symlink() or path.stat().st_size > 32 * 1024
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
        raise RuntimeError('fixed P4 final program changed')
    return path


def writer_container_name(task_id):
    """One stable Docker name lets reconciliation identify the old writer."""
    if not _uuid(task_id):
        raise RuntimeError('P4 writer task identity invalid')
    return 'etl-ai-p4-final-' + UUID(task_id).hex


def _java(network, name, source, args, role, password, *, test_mode=False):
    if role not in {'runner', 'verifier', 'fencer'} or not 1 <= len(password) <= 128 or (
            b'\n' in password or b'\r' in password):
        raise RuntimeError('P4 trial credential invalid')
    if test_mode and (role != 'runner' or args[-1] not in {
            'ROLLBACK_BEFORE_LEDGER', 'HOLD_GUARD_1500', 'DROP_COMMIT_ACK',
            'HOLD_AFTER_FINAL_30S', 'WAIT_GUARD_MARKER',
            'WAIT_FENCE_MARKER'}):
        raise RuntimeError('P4 isolated fault request invalid')
    command = ['docker', 'run', '--rm', '-i', '--pull=never', '--name', name,
               '--network', network, '--read-only', '--user', '10001:10001',
               '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
               '--pids-limit', '128', '--cap-drop', 'ALL',
               '--security-opt', 'no-new-privileges:true',
               '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
               '-v', f'{source}:/probe/{source.name}:ro,z',
               *(['-e', 'ETL_AI_P4_TEST_ONLY=isolated'] if test_mode else []),
               '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp',
               '-Djava.net.preferIPv4Stack=true',
               '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar',
               '/probe/' + source.name, *args]
    result = subprocess.run(command, input=password + b'\n',
                            capture_output=True, timeout=120, check=False)
    if result.returncode != 0:
        diagnostic = result.stderr.decode(errors='replace').lower()
        state = re.search(r'p4_cause=([a-z]+) sqlstate=([0-9a-z]+) '
                          r'phase=([a-z_]+)', diagnostic)
        category = next((label for label, marker in (
            ('permission', 'permission denied'),
            ('missing', 'does not exist'),
            ('duplicate', 'duplicate key'),
            ('oracle', 'oracle mismatch'),
            ('scope', 'scope invalid'),
            ('sql', 'sqlexception'),
            ('java', 'exception'),
        ) if marker in diagnostic), 'unknown')
        if state:
            category = state.group(1) + ':' + state.group(2) + ':' + state.group(3)
        return {'status': 'PROGRAM_FAILED', 'category': category}
    try:
        output = result.stdout
        if test_mode and args[-1] in {'WAIT_GUARD_MARKER', 'WAIT_FENCE_MARKER'}:
            lines = output.splitlines()
            expected_marker = (b'P4_GUARD_WAIT_STARTED' if
                               args[-1] == 'WAIT_GUARD_MARKER' else
                               b'P4_FENCE_WAIT_STARTED')
            if len(lines) != 2 or lines[0] != expected_marker:
                raise RuntimeError('P4 guard wait marker absent')
            output = lines[1]
        return json.loads(output)
    except (ValueError, UnicodeError) as error:
        raise RuntimeError('P4 final program reply malformed') from error


def publish_once(network, worker, scope, reservation, password_for, pulse):
    """Issue one JDBC attempt, then observe with a separate read-only role.

    The return remains UNKNOWN until PostgreSQL records a reconciliation.
    No caller may invoke this again for the same reserved attempt.
    """
    contract = validate(scope, reservation)
    writer = _fixed_source('P4FinalWriter.java', WRITER_DIGEST)
    verifier = _fixed_source('P4FinalVerifier.java', VERIFIER_DIGEST)
    pulse()
    password = password_for('runner')
    try:
        written = _java(network, writer_container_name(contract['task_id']), writer,
                        [contract['run_id'], contract['scope_key'],
                         contract['staging_table']], 'runner', password)
    finally:
        password = b''
    pulse()
    password = password_for('verifier')
    try:
        observed = _java(network, worker, verifier,
                         [contract['run_id'], contract['scope_key']],
                         'verifier', password)
    finally:
        password = b''
    pulse()
    if (observed != {'status': 'VERIFIED_COMMITTED', 'final_rows': 1,
                     'ledger_rows': 1, 'read_only': True}):
        raise RuntimeError('P4 final independent observation requires reconciliation '
                           + str({'writer': written, 'verifier': observed}))
    if written != {'status': 'COMMIT_ACKNOWLEDGED'} and not (
            isinstance(written, dict) and written.get('status') == 'PROGRAM_FAILED'):
        raise RuntimeError('P4 final writer reply inconsistent')
    writer_ack = ('COMMIT_ACKNOWLEDGED' if
                  written == {'status': 'COMMIT_ACKNOWLEDGED'} else 'UNKNOWN')
    evidence = {
        'profile': contract['profile'], 'project_id': contract['project_id'],
        'run_id': contract['run_id'], 'task_id': contract['task_id'],
        'epoch': contract['epoch'], 'intent_id': contract['intent_id'],
        'contract_digest': reservation['contract_digest'],
        'staging_evidence_digest': contract['staging_evidence_digest'],
        'batch_key': contract['batch_key'], 'scope_key': contract['scope_key'],
        'target_schema': contract['target_schema'],
        'target_table': contract['target_table'],
        'expected_rows': contract['expected_rows'],
        'final_rows': observed['final_rows'],
        'ledger_rows': observed['ledger_rows'],
        'verdict': 'PASS', 'read_only': observed['read_only'],
        'verifier_role': 'etl_ai_p0_verifier',
        'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
        'verifier_program_sha256': VERIFIER_DIGEST,
        'writer_ack': writer_ack, 'external_result': 'UNKNOWN',
        'automatic_replay': False,
    }
    return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
            'epoch': scope['epoch'],
            'contract_digest': reservation['contract_digest'],
            'writer_ack': writer_ack, 'evidence': evidence,
            'independent_final_verification': 'PASS',
            'external_result': 'UNKNOWN', 'automatic_replay': False}
