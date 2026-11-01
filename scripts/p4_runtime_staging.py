"""Single-attempt dedicated-role Hop staging and independent value oracle.

The host controller owns the lease and supplies an immutable, DB-checked Run
scope. This callback cannot publish final data or retry a failed attempt.
"""
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path

import p4_runtime_schema as schema
import p4_runtime_secrets as private
import p4_runtime_stage_table as table_gate
from p4_runtime_customer_profile import (
    CUSTOMER,
    DECIMAL,
    DECIMAL_ZERO,
    SYNTHETIC,
    profile,
)
from p4_verifier_probe import IMAGE

ROOT = Path(__file__).resolve().parents[1]
VERIFIER_SOURCE = ROOT / 'scripts' / 'P4RuntimeStageVerifier.java'
VERIFIER_DIGEST = 'fa87c736b3a61594c7c0df2ee7f8cc9709c3fefb7722303def97e9c205b2ae5a'
PROFILE = 'P4_RUN_SYNTHETIC_V1'
CUSTOMER_VERIFIER_SOURCE = ROOT / 'scripts' / 'P4RuntimeCustomerStageVerifier.java'
CUSTOMER_VERIFIER_DIGEST = '98c1ace6c2db46bfbf74cc4b13373626249cfe6e0fd97c2bf31025f0f22ce3b7'
DECIMAL_VERIFIER_SOURCE = ROOT / 'scripts' / 'P4RuntimeDecimalStageVerifier.java'
DECIMAL_VERIFIER_DIGEST = 'ae4ac3032b160d5117881c0f16045a96bb100d86dc21530fb364c59bc9a871bb'
ZERO_VERIFIER_SOURCE = ROOT / 'scripts' / 'P4RuntimeZeroStageVerifier.java'
ZERO_VERIFIER_DIGEST = '73fbb590ad04468b76b93f0458d75b01b103b4c8a2d7f75aab4a89f4e7b9b6e8'
VERIFIERS = {
    SYNTHETIC: (VERIFIER_SOURCE, VERIFIER_DIGEST, 1, 1),
    CUSTOMER: (CUSTOMER_VERIFIER_SOURCE, CUSTOMER_VERIFIER_DIGEST, 5, 2),
    DECIMAL: (DECIMAL_VERIFIER_SOURCE, DECIMAL_VERIFIER_DIGEST, 5, 5),
    DECIMAL_ZERO: (ZERO_VERIFIER_SOURCE, ZERO_VERIFIER_DIGEST, 0, 0),
}


def _network(network):
    if not isinstance(network, str) or not re.fullmatch(r'etl-ai-p4-[a-z0-9-]{1,50}', network):
        raise RuntimeError('P4 runtime network name invalid')
    response = subprocess.run(['docker', 'network', 'inspect', network],
                              capture_output=True, timeout=15, check=True)
    items = json.loads(response.stdout)
    if (len(items) != 1 or items[0].get('Internal') is not True or
            schema.LAB_ID not in items[0].get('Containers', {})):
        raise RuntimeError('P4 runtime network is not isolated with the lab')


def _source(profile_name):
    source, expected, _, _ = VERIFIERS[profile_name]
    if (not source.is_file() or source.is_symlink() or
            source.stat().st_size > 16 * 1024 or
            hashlib.sha256(source.read_bytes()).hexdigest() != expected):
        raise RuntimeError('fixed P4 runtime verifier source changed')


def _container(args, password, *, timeout):
    result = subprocess.run(args, input=password + b'\n', capture_output=True,
                            timeout=timeout, check=False)
    if result.returncode != 0 or len(result.stdout) > 4096:
        raise RuntimeError('P4 runtime stage container failed; output withheld')
    try:
        return json.loads(result.stdout)
    except (ValueError, UnicodeError) as error:
        raise RuntimeError('P4 runtime stage reply malformed') from error


def stage(network, scope, envelope, members, pulse):
    """Execute Hop once and check the exact synthetic row with a separate role."""
    table = table_gate._destination(scope, envelope, members)
    profile_name = profile(envelope['manifest'])
    verifier_source, verifier_digest, input_count, output_count = VERIFIERS[profile_name]
    if schema.STAGE != scope['staging_schema']:
        raise RuntimeError('P4 runtime staging destination changed')
    table_gate._lab_gate()
    _network(network)
    _source(profile_name)
    if not callable(pulse):
        raise TypeError('P4 heartbeat callback missing')
    pulse()
    name = 'etl-ai-p4-stage-' + secrets.token_hex(5)
    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-stage-') as temporary:
        folder = Path(temporary)
        for filename, content in members.items():
            if (not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', filename) or
                    not isinstance(content, bytes)):
                raise RuntimeError('P4 bound member invalid')
            descriptor = os.open(folder / filename,
                                 os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600)
            with os.fdopen(descriptor, 'wb') as output:
                output.write(content)
        args = [
            'docker', 'run', '--rm', '-i', '--pull=never', '--name', name,
            '--network', network, '--read-only',
            '--user', f'{os.getuid()}:{os.getgid()}', '--memory', '1g',
            '--memory-swap', '1g', '--cpus', '1', '--pids-limit', '128',
            '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
            '--tmpfs', f'/tmp:rw,nosuid,nodev,size=512m,uid={os.getuid()},gid={os.getgid()},mode=0700',
            '-v', f'{folder}:/bundle:ro,z',
            '-v', f'{ROOT / "scripts/run_p4_bound_staging.py"}:/runner.py:ro,z',
            '-v', f'{ROOT / "scripts/p4_bound_bundle.py"}:/p4_bound_bundle.py:ro,z',
            '--entrypoint', 'python3', IMAGE, '/runner.py',
            '--run-id', scope['run_id'], '--task-id', scope['task_id'],
            '--epoch', str(scope['epoch']),
            '--staging-manifest-digest', scope['staging_manifest_digest'],
            '--bound-hpl-sha256', scope['bound_hpl_sha256'],
            '--staging-schema', schema.STAGE,
        ]
        password = private.read('runner')
        try:
            hop = _container(args, password, timeout=180)
        finally:
            password = b''
    pulse()
    expected_rows = [item['source_row_count'] for item in
                     envelope['manifest']['source_bindings']]
    if (hop.get('status') != 'HOP_STAGING_COMPLETED' or
            hop.get('run_id') != scope['run_id'] or
            hop.get('task_id') != scope['task_id'] or
            hop.get('epoch') != scope['epoch'] or
            hop.get('staging_table') != table or
            hop.get('input_rows') != expected_rows or
            expected_rows != [input_count] or
            hop.get('hop_output_rows') != output_count or
            hop.get('independent_verification') != 'PENDING' or
            hop.get('final_write') is not False):
        raise RuntimeError('P4 runtime Hop evidence rejected')
    table_gate._lab_gate()
    _network(network)
    _source(profile_name)
    args = [
        'docker', 'run', '--rm', '-i', '--pull=never', '--name', name + '-verify',
        '--network', network, '--read-only', '--user', '10001:10001',
        '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
        '--pids-limit', '128', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
        '-v', f'{verifier_source}:/probe/{verifier_source.name}:ro,z',
        '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp',
        '-Djava.net.preferIPv4Stack=true', '-cp',
        '/opt/hop/lib/jdbc/vertica-jdbc.jar', '/probe/' + verifier_source.name,
        table,
    ]
    password = private.read('verifier')
    try:
        checked = _container(args, password, timeout=120)
    finally:
        password = b''
    pulse()
    if checked != {'staging_rows': output_count, 'value_oracle': 'PASS',
                   'final_write': False}:
        raise RuntimeError('P4 runtime independent oracle rejected')
    evidence = {
        'profile': profile_name, 'run_id': scope['run_id'],
        'task_id': scope['task_id'], 'epoch': scope['epoch'],
        'intent_id': envelope['intent_id'],
        'staging_manifest_digest': scope['staging_manifest_digest'],
        'bound_hpl_sha256': scope['bound_hpl_sha256'],
        'staging_table': table, 'hop_output_rows': output_count,
        'verifier_rows': checked['staging_rows'], 'value_oracle': 'PASS',
        'read_only': True, 'final_write': False,
        'verifier_role': private.ROLES['verifier'],
        'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
        'verifier_program_sha256': verifier_digest,
    }
    return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
            'epoch': scope['epoch'], 'final_write': False,
            'independent_verification': 'PASS', 'evidence': evidence}
