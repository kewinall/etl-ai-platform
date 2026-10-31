"""One-shot isolated Vertica staging probe; never starts P4 live dispatch.

Uses the existing P0 trial roles only during the test. A local lab administrator
creates and removes fresh P4-only tables; neither Hop nor verifier has DDL.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

from p4_verifier_probe import FLOOR_KIB, IMAGE, LAB, inspect, memory_kib

ROOT = Path(__file__).resolve().parents[1]
PYTHON_IMAGE = ('python:3.12-slim@sha256:'
                'aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159')
CASES = ('csv', 'xlsx', 'bad_type')
ADMIN_CODE = '''import os,subprocess,sys
with open('/run/secrets/vertica_password') as f:
    password=f.read().strip()
os.environ['VSQL_PASSWORD']=password
result=subprocess.run(['/opt/vertica/bin/vsql','-X','-h','127.0.0.1','-p','5433',
    '-U','dbadmin','-d','AIServer','-v','ON_ERROR_STOP=1','-A','-t'],
    input=sys.stdin.read(),universal_newlines=True,stdout=subprocess.PIPE,
    stderr=subprocess.PIPE)
sys.stdout.write(result.stdout.replace(password,'<REDACTED>'))
sys.stderr.write(result.stderr.replace(password,'<REDACTED>'))
sys.exit(result.returncode)
'''


def command(args, *, input_bytes=None, timeout=120):
    return subprocess.run(args, input=input_bytes, capture_output=True,
                          timeout=timeout, check=True)


def admin(sql):
    result = subprocess.run(['docker', 'exec', '-i', LAB, 'python3', '-c', ADMIN_CODE],
                            input=sql.encode(), capture_output=True, timeout=40,
                            check=False)
    if result.returncode != 0:
        diagnostic = (result.stdout + result.stderr).decode(errors='replace').lower()
        category = next((name for name, marker in (
            ('syntax', 'syntax error'), ('permission', 'permission denied'),
            ('exists', 'already exists'), ('connection', 'connection refused'),
            ('unsupported', 'not supported'), ('missing', 'does not exist'),
        ) if marker in diagnostic), 'unknown')
        excerpt = re.sub(r'[^ -~\n]', '?', diagnostic)[-240:].strip()
        raise RuntimeError(f'isolated staging SQL failed ({category}): {excerpt}')
    return result.stdout.decode().strip()


def credential(role):
    if role not in {'runner', 'verifier'}:
        raise RuntimeError('unsupported trial role')
    name = 'etl_ai_p0_' + role
    code = ("from pathlib import Path; import sys; "
            "sys.stdout.buffer.write(Path('/data/etl-ai-p0-secrets/" + name + "').read_bytes())")
    password = command(['docker', 'exec', LAB, 'python3', '-c', code], timeout=20).stdout.strip()
    if not 1 <= len(password) <= 128 or b'\n' in password or b'\r' in password:
        raise RuntimeError('trial credential invalid')
    return password


def p0_final_counts():
    tables = ('batch_ledger', 'target_customer_counts', 'target_rows', 'target_groups')
    result = admin('SELECT ' + ','.join(
        f'(SELECT COUNT(*) FROM etl_ai_p0_20261028.{table})' for table in tables) + ';')
    counts = result.split('|')
    if len(counts) != len(tables) or any(not item.strip().isdigit() for item in counts):
        raise RuntimeError('P0 final baseline unavailable')
    return tuple(int(item.strip()) for item in counts)


def bundle(root):
    command(['docker', 'run', '--rm', '--pull=never', '--network', 'host',
             '-e', f'P4_OUT_UID={os.getuid()}', '-e', f'P4_OUT_GID={os.getgid()}',
             '-v', f'{ROOT / "backend"}:/work/backend:ro,z',
             '-v', f'{ROOT / "scripts"}:/work/scripts:ro,z',
             '-v', f'{root}:/out:rw,Z', '-w', '/work', PYTHON_IMAGE,
             'sh', '-c', ('pip install --quiet -r backend/requirements-dev.lock && '
                          'PYTHONPATH=/work/backend:/work/backend/tests '
                          'python scripts/generate_p4_staging_probe.py')], timeout=180)
    records = {}
    for case in CASES:
        record = json.loads((root / case / 'binding.json').read_text())
        if (record['staging_schema'] != 'etl_ai_p4_trial'
                or record['staging_only'] is not True
                or record['final_write_authorized'] is not False
                or not re.fullmatch(r'stg_[0-9a-f]{32}', record['staging_table'])
                or len(record['staging_columns']) != len(record['target_spec']['fields'])):
            raise RuntimeError('generated staging bundle invalid')
        records[case] = record
    if len({record['staging_table'] for record in records.values()}) != len(CASES):
        raise RuntimeError('staging table collision')
    return records


def run_worker(network, root, case, password, worker):
    result = subprocess.run([
        'docker', 'run', '--rm', '-i', '--pull=never', '--name', worker,
        '--network', network, '--read-only', '--user', '10001:10001',
        '--memory', '1g', '--memory-swap', '1g', '--cpus', '1', '--pids-limit', '128',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=512m,uid=10001,gid=10001,mode=0700',
        '-v', f'{root}:/bundle:ro,z',
        '-v', f'{ROOT / "backend/tests/fixtures/hop"}:/fixtures:ro,z',
        '-v', f'{ROOT / "scripts/run_p4_staging_vertica.py"}:/probe.py:ro,z',
        '--entrypoint', 'python3', IMAGE, '/probe.py', case,
    ], input=password + b'\n', capture_output=True, timeout=180, check=False)
    if result.returncode != 0:
        raise RuntimeError(f'isolated Hop staging failed ({case}); output withheld')
    try:
        outcome = json.loads(result.stdout.decode())
    except (UnicodeError, ValueError) as error:
        raise RuntimeError('Hop staging result malformed') from error
    if outcome.get('status') != 'PASS' or outcome.get('staging_only') is not True:
        raise RuntimeError('Hop staging result rejected')
    return outcome


def run_bound_worker(network, root, record, password, worker):
    """Exercise the Run-bound receiver and fixed Hop invocation on CSV fixture."""
    folder = root / 'csv-bound'
    folder.mkdir(mode=0o755)
    manifest = {key: value for key, value in record.items()
                if key not in {'source_row_count', 'target_spec'}}
    source = (root / 'csv' / 'source').read_bytes()
    (folder / 'bound.hpl').write_bytes((root / 'csv' / 'bound.hpl').read_bytes())
    (folder / 'source-01').write_bytes(source)
    task_id = str(uuid4())
    envelope = {'intent_id': str(uuid4()),
                'run_id': manifest['run_id'], 'task_id': task_id, 'epoch': 1,
                'external_result': 'UNKNOWN', 'manifest': manifest,
                'source_files': [{'node_id': 'fixture-source',
                                  'source_id': manifest['source_bindings'][0]['source_id'],
                                  'name': 'source-01',
                                  'sha256': hashlib.sha256(source).hexdigest(),
                                  'bytes': len(source)}]}
    (folder / 'bundle.json').write_text(json.dumps(envelope))
    command_line = [
        'docker', 'run', '--rm', '-i', '--pull=never', '--name', worker,
        '--network', network, '--read-only', '--user', '10001:10001',
        '--memory', '1g', '--memory-swap', '1g', '--cpus', '1', '--pids-limit', '128',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=512m,uid=10001,gid=10001,mode=0700',
        '-v', f'{folder}:/bundle:ro,z',
        '-v', f'{ROOT / "scripts/run_p4_bound_staging.py"}:/runner.py:ro,z',
        '-v', f'{ROOT / "scripts/p4_bound_bundle.py"}:/p4_bound_bundle.py:ro,z',
        '--entrypoint', 'python3', IMAGE, '/runner.py',
        '--run-id', manifest['run_id'], '--task-id', task_id, '--epoch', '1',
        '--staging-manifest-digest', manifest['manifest_digest'],
        '--bound-hpl-sha256', manifest['bound_hpl_sha256'],
    ]
    before = admin(f'SELECT COUNT(*) FROM etl_ai_p4_trial.{manifest["staging_table"]};')
    wrong = command_line.copy()
    wrong[wrong.index('--staging-manifest-digest') + 1] = '0' * 64
    refused = subprocess.run(wrong, input=password + b'\n', capture_output=True,
                             timeout=30, check=False)
    if (refused.returncode == 0 or
            admin(f'SELECT COUNT(*) FROM etl_ai_p4_trial.{manifest["staging_table"]};') != before):
        raise RuntimeError('mismatched Run bundle was not fenced before Hop')
    result = subprocess.run(command_line, input=password + b'\n',
                            capture_output=True, timeout=180, check=False)
    if result.returncode != 0:
        raise RuntimeError('Run-bound isolated Hop staging failed; output withheld')
    try:
        outcome = json.loads(result.stdout.decode())
    except (UnicodeError, ValueError) as error:
        raise RuntimeError('Run-bound Hop staging result malformed') from error
    if (outcome.get('status') != 'HOP_STAGING_COMPLETED'
            or outcome.get('independent_verification') != 'PENDING'
            or outcome.get('final_write') is not False
            or outcome.get('staging_table') != manifest['staging_table']):
        raise RuntimeError('Run-bound Hop staging result rejected')
    return {'case': 'csv', 'status': 'PASS', 'hop_exit': 0,
            'hop_source_rows': outcome['input_rows'][0],
            'hop_output_rows': outcome['hop_output_rows'],
            'rejected': False, 'staging_only': True, 'final_write': False,
            'run_bound_receiver': True}


def verify(network, case, table, password, worker):
    result = subprocess.run([
        'docker', 'run', '--rm', '-i', '--pull=never', '--name', worker,
        '--network', network, '--read-only', '--user', '10001:10001',
        '--memory', '512m', '--memory-swap', '512m', '--cpus', '1', '--pids-limit', '128',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
        '-v', f'{ROOT / "scripts/P4StagingVerifier.java"}:/probe/P4StagingVerifier.java:ro,z',
        '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp',
        '-Djava.net.preferIPv4Stack=true', '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar',
        '/probe/P4StagingVerifier.java', table, case,
    ], input=password + b'\n', capture_output=True, timeout=120, check=False)
    if result.returncode != 0:
        raise RuntimeError(f'independent staging verifier failed ({case}); output withheld')
    try:
        outcome = json.loads(result.stdout.decode())
    except (UnicodeError, ValueError) as error:
        raise RuntimeError('verifier result malformed') from error
    if outcome.get('value_oracle') != 'PASS' or outcome.get('final_write') is not False:
        raise RuntimeError('verifier result rejected')
    return outcome


def run():
    state = inspect()
    if (state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('lab must be stopped at original resource limits')
    if memory_kib() < 7 * 1024 * 1024 or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('host resource preflight failed')
    command(['docker', 'image', 'inspect', IMAGE])
    command(['docker', 'image', 'inspect', PYTHON_IMAGE])
    network = 'etl-ai-p4-stage-' + secrets.token_hex(5)
    worker = network + '-worker'
    network_created = lab_started = lab_connected = False
    violation = threading.Event()
    stop_watch = threading.Event()
    minimum = memory_kib()
    created = []

    def watch():
        nonlocal minimum
        while not stop_watch.wait(1):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB:
                violation.set()
                subprocess.run(['docker', 'stop', '--time', '1', worker],
                               capture_output=True, check=False)
                subprocess.run(['docker', 'stop', '--time', '1', LAB],
                               capture_output=True, check=False)
                return

    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-vertica-') as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        records = bundle(root)
        try:
            command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
            command(['docker', 'network', 'create', '--internal', network])
            network_created = True
            command(['docker', 'start', LAB], timeout=90)
            lab_started = True
            command(['docker', 'network', 'connect', '--alias', LAB, network, LAB])
            lab_connected = True
            for _ in range(90):
                minimum = min(minimum, memory_kib())
                if minimum < FLOOR_KIB + 512 * 1024:
                    raise RuntimeError('host reserve below startup gate')
                if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                    break
                time.sleep(1)
            else:
                raise RuntimeError('Vertica lab not healthy')
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                baseline = p0_final_counts()
                admin('CREATE SCHEMA IF NOT EXISTS etl_ai_p4_trial;\n'
                      'GRANT USAGE ON SCHEMA etl_ai_p4_trial TO etl_ai_p0_runner, etl_ai_p0_verifier;')
                results = []
                for case, record in records.items():
                    if violation.is_set():
                        raise RuntimeError('3 GiB memory floor breached')
                    table = record['staging_table']
                    columns = ','.join(item['staging_column'] + ' VARCHAR(4000)'
                                       for item in record['staging_columns'])
                    admin(f'CREATE TABLE etl_ai_p4_trial.{table} ({columns});\n'
                          f'GRANT SELECT, INSERT ON etl_ai_p4_trial.{table} TO etl_ai_p0_runner;\n'
                          f'GRANT SELECT ON etl_ai_p4_trial.{table} TO etl_ai_p0_verifier;')
                    created.append(table)
                    runner = credential('runner')
                    try:
                        hop = (run_bound_worker(network, root, record, runner, worker)
                               if case == 'csv' else
                               run_worker(network, root, case, runner, worker))
                    finally:
                        runner = b''
                    if violation.is_set():
                        raise RuntimeError('3 GiB memory floor breached')
                    verifier = credential('verifier')
                    try:
                        checked = verify(network, case, table, verifier, worker)
                    finally:
                        verifier = b''
                    if (hop['case'] != checked['case']
                            or (case != 'bad_type' and hop['hop_output_rows'] != checked['staging_rows'])
                            or (case == 'bad_type' and checked['staging_rows'] != 0)):
                        raise RuntimeError('Hop and verifier row counts differ')
                    if p0_final_counts() != baseline:
                        raise RuntimeError('P0 final or ledger changed during staging test')
                    results.append({**hop, **checked})
                if violation.is_set():
                    raise RuntimeError('3 GiB memory floor breached')
                return {'status': 'PASS', 'cases': results, 'database': 'isolated Vertica',
                        'credential_copy': False, 'final_write': False,
                        'p0_final_and_ledger_unchanged': True,
                        'minimum_available_gib': round(minimum / 1024**2, 2)}
            finally:
                stop_watch.set()
                watcher.join(timeout=3)
                if lab_started and inspect()['State']['Running']:
                    for table in created:
                        try:
                            admin(f'DROP TABLE etl_ai_p4_trial.{table};')
                        except RuntimeError:
                            pass  # Cleanup failure is checked below via catalog readback.
                    if created:
                        count = admin("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema='etl_ai_p4_trial' "
                                      "AND table_name IN (" + ','.join("'" + table + "'" for table in created) + ");")
                        if count != '0':
                            raise RuntimeError('isolated staging tables were not removed')
        finally:
            stop_watch.set()
            subprocess.run(['docker', 'stop', '--time', '1', worker],
                           capture_output=True, check=False)
            if lab_connected:
                subprocess.run(['docker', 'network', 'disconnect', '-f', network, LAB],
                               capture_output=True, check=False)
            if lab_started:
                subprocess.run(['docker', 'stop', '--time', '10', LAB],
                               capture_output=True, check=False)
            if network_created:
                subprocess.run(['docker', 'network', 'rm', network],
                               capture_output=True, check=False)
            restore = subprocess.run(['docker', 'update', '--memory', '8g',
                                      '--memory-swap', '16g', LAB],
                                     capture_output=True, check=False)
            final = inspect()
            leftover = subprocess.run(['docker', 'network', 'inspect', network],
                                      capture_output=True, check=False)
            if (restore.returncode != 0 or final['State']['Running']
                    or final['HostConfig']['Memory'] != 8 * 1024**3
                    or final['HostConfig']['MemorySwap'] != 16 * 1024**3
                    or leftover.returncode == 0):
                raise RuntimeError('P4 lab cleanup verification failed')


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print('P4 isolated Vertica staging refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
