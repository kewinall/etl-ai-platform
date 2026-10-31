"""API-created synthetic Run through one bounded Hop staging and verifier.

Uses isolated PostgreSQL, the stopped P0 lab at temporary 6 GiB, and only
the authorized trial runner/verifier credentials. Live dispatch stays paused.
"""
import json
import os
import re
import secrets
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from p4_bound_bundle import read_archive
from p4_verifier_probe import FLOOR_KIB, IMAGE, LAB, inspect, memory_kib
from test_p4_staging_vertica import admin, command, credential, p0_final_counts

ROOT = Path(__file__).resolve().parents[1]


def line(process, timeout):
    if not select.select([process.stdout], [], [], timeout)[0]:
        raise RuntimeError('API Run fixture did not answer')
    raw = process.stdout.readline()
    if not raw:
        diagnostic = process.stderr.read() if process.poll() is not None else ''
        kinds = re.findall(r'^([A-Za-z_]+(?:Error|Exception)):', diagnostic,
                           re.MULTILINE)
        kind = kinds[-1] if kinds else 'unknown'
        raise RuntimeError('API Run fixture stopped early (' + kind + ')')
    return json.loads(raw)


def run_hop(network, folder, scope, worker):
    args = ['docker', 'run', '--rm', '-i', '--pull=never', '--name', worker,
            '--network', network, '--read-only',
            '--user', f'{os.getuid()}:{os.getgid()}',
            '--memory', '1g', '--memory-swap', '1g', '--cpus', '1', '--pids-limit', '128',
            '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
            '--tmpfs', f'/tmp:rw,nosuid,nodev,size=512m,uid={os.getuid()},gid={os.getgid()},mode=0700',
            '-v', f'{folder}:/bundle:ro,z',
            '-v', f'{ROOT / "scripts/run_p4_bound_staging.py"}:/runner.py:ro,z',
            '-v', f'{ROOT / "scripts/p4_bound_bundle.py"}:/p4_bound_bundle.py:ro,z',
            '--entrypoint', 'python3', IMAGE, '/runner.py',
            '--run-id', scope['run_id'], '--task-id', scope['task_id'],
            '--epoch', str(scope['epoch']),
            '--staging-manifest-digest', scope['staging_manifest_digest'],
            '--bound-hpl-sha256', scope['bound_hpl_sha256']]
    password = credential('runner')
    try:
        result = subprocess.run(args, input=password + b'\n', capture_output=True,
                                timeout=180, check=False)
    finally:
        password = b''
    if result.returncode != 0:
        raise RuntimeError('API Run Hop staging failed; output withheld')
    outcome = json.loads(result.stdout)
    if (outcome.get('status') != 'HOP_STAGING_COMPLETED'
            or outcome.get('run_id') != scope['run_id']
            or outcome.get('task_id') != scope['task_id']
            or outcome.get('epoch') != scope['epoch']
            or outcome.get('input_rows') != [1]
            or outcome.get('hop_output_rows') != 1
            or outcome.get('independent_verification') != 'PENDING'
            or outcome.get('final_write') is not False):
        raise RuntimeError('API Run Hop result scope or rows rejected')
    return outcome


def verify(network, table, worker):
    args = ['docker', 'run', '--rm', '-i', '--pull=never', '--name', worker,
            '--network', network, '--read-only', '--user', '10001:10001',
            '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
            '--pids-limit', '128', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges:true',
            '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
            '-v', f'{ROOT / "scripts/P4RunVerifier.java"}:/probe/P4RunVerifier.java:ro,z',
            '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp',
            '-Djava.net.preferIPv4Stack=true', '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar',
            '/probe/P4RunVerifier.java', table]
    password = credential('verifier')
    try:
        result = subprocess.run(args, input=password + b'\n', capture_output=True,
                                timeout=120, check=False)
    finally:
        password = b''
    if result.returncode != 0:
        raise RuntimeError('API Run independent verifier failed; output withheld')
    outcome = json.loads(result.stdout)
    if outcome != {'staging_rows': 1, 'value_oracle': 'PASS', 'final_write': False}:
        raise RuntimeError('API Run independent oracle rejected')
    return outcome


def run():
    state = inspect()
    if (state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('Vertica lab must be stopped at original limits')
    if memory_kib() < 7 * 1024 * 1024 or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('host resource preflight failed')
    command(['docker', 'image', 'inspect', IMAGE])
    prefix = 'etl-ai-p4-api-' + secrets.token_hex(5)
    pgnet, vnet = prefix + '-pg', prefix + '-vertica'
    db, fixture, worker = prefix + '-db', prefix + '-fixture', prefix + '-worker'
    test_image, pg_image = prefix + '-test-image', prefix + '-pg-image'
    networks = []
    lab_started = lab_connected = False
    fixture_process = None
    table = None
    stop_watch = threading.Event()
    violation = threading.Event()
    minimum = memory_kib()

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

    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-api-run-') as temporary:
        root = Path(temporary)
        try:
            command(['docker', 'build', '--pull=false', '-f',
                     'backend/Dockerfile.test', '-t', test_image, 'backend'], timeout=180)
            command(['docker', 'build', '--pull=false', '-t', pg_image,
                     'database'], timeout=180)
            command(['docker', 'network', 'create', '--internal', pgnet])
            networks.append(pgnet)
            command(['docker', 'run', '-d', '--name', db, '--network', pgnet,
                     '--network-alias', 'db', '--memory', '768m',
                     '-e', 'POSTGRES_HOST_AUTH_METHOD=trust',
                     '-e', 'POSTGRES_DB=etl_ai_test', pg_image])
            for _ in range(30):
                if subprocess.run(['docker', 'exec', db, 'pg_isready', '-U',
                                   'postgres', '-d', 'etl_ai_test'],
                                  capture_output=True, check=False).returncode == 0:
                    break
                time.sleep(1)
            else:
                raise RuntimeError('isolated PostgreSQL not ready')
            fixture_process = subprocess.Popen([
                'docker', 'run', '--rm', '-i', '--name', fixture, '--network', pgnet,
                '--memory', '768m', '--user', f'{os.getuid()}:{os.getgid()}',
                '-v', f'{root}:/tmp/artifacts:rw,Z',
                '-v', f'{ROOT / "scripts"}:/work/scripts:ro,z',
                '-e', 'ETL_AI_DATABASE_URL=postgresql://postgres@db/etl_ai_test',
                '-e', 'ETL_AI_ARTIFACT_ROOT=/tmp/artifacts',
                test_image, 'python', 'tests/p4_run_recovery_fixture.py', 'serve'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1)
            ready = line(fixture_process, 180)['ready']
            scope = {key: ready[key] for key in ('run_id', 'task_id', 'epoch',
                                                'staging_manifest_digest',
                                                'bound_hpl_sha256')}
            envelope, members = read_archive((root / 'p4-bound-api.tar').read_bytes(),
                                             **scope)
            if (envelope['intent_id'] != ready['intent_id']
                    or ready['source_rows'] != [1]
                    or envelope['manifest']['staging_table'] != ready['staging_table']):
                raise RuntimeError('API Run sealed bundle scope mismatch')
            folder = root / 'worker-bundle'
            folder.mkdir(mode=0o700)
            for name, content in members.items():
                target = folder / name
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, 'wb') as output:
                    output.write(content)
            if memory_kib() < 7 * 1024 * 1024:
                raise RuntimeError('host reserve below Vertica startup gate')
            command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
            command(['docker', 'network', 'create', '--internal', vnet])
            networks.append(vnet)
            command(['docker', 'start', LAB], timeout=90)
            lab_started = True
            command(['docker', 'network', 'connect', '--alias', LAB, vnet, LAB])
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
                table = ready['staging_table']
                columns = ','.join(item['staging_column'] + ' VARCHAR(4000)'
                                   for item in ready['staging_columns'])
                admin('CREATE SCHEMA IF NOT EXISTS etl_ai_p4_trial;\n'
                      'GRANT USAGE ON SCHEMA etl_ai_p4_trial TO '
                      'etl_ai_p0_runner, etl_ai_p0_verifier;')
                admin(f'CREATE TABLE etl_ai_p4_trial.{table} ({columns});\n'
                      f'GRANT SELECT, INSERT ON etl_ai_p4_trial.{table} TO etl_ai_p0_runner;\n'
                      f'GRANT SELECT ON etl_ai_p4_trial.{table} TO etl_ai_p0_verifier;')
                fixture_process.stdin.write('gate\n')
                fixture_process.stdin.flush()
                if line(fixture_process, 20) != {'started_gate': 'PASS'}:
                    raise RuntimeError('API Run started gate denied before Hop')
                hop = run_hop(vnet, folder, scope, worker)
                if violation.is_set():
                    raise RuntimeError('3 GiB memory floor breached')
                checked = verify(vnet, table, worker)
                if (hop['hop_output_rows'] != checked['staging_rows']
                        or p0_final_counts() != baseline):
                    raise RuntimeError('verifier rows or P0 final baseline changed')
                fixture_process.stdin.write('done\n')
                fixture_process.stdin.flush()
                pulse = line(fixture_process, 20)
                if pulse.get('heartbeat_ok') is not True or pulse.get('heartbeat_count', 0) < 1:
                    raise RuntimeError('API Run heartbeat failed during Hop')
                fixture_process.wait(timeout=30)
                if fixture_process.returncode != 0:
                    raise RuntimeError('API Run fixture failed after Hop')
                return {'status': 'PASS', 'run_id': ready['run_id'],
                        'task_id': ready['task_id'], 'grant': 'CONSUMED',
                        'staging_rows': checked['staging_rows'],
                        'value_oracle': checked['value_oracle'],
                        'heartbeat_10s': pulse['heartbeat_count'], 'final_write': False,
                        'p0_final_and_ledger_unchanged': True,
                        'minimum_available_gib': round(minimum / 1024**2, 2)}
            finally:
                stop_watch.set()
                watcher.join(timeout=3)
                if lab_started and inspect()['State']['Running'] and table:
                    admin(f'DROP TABLE etl_ai_p4_trial.{table};')
                    count = admin("SELECT COUNT(*) FROM v_catalog.tables WHERE "
                                  "table_schema='etl_ai_p4_trial' AND "
                                  f"table_name='{table}';")
                    if count != '0':
                        raise RuntimeError('API Run staging table cleanup failed')
        finally:
            stop_watch.set()
            if fixture_process and fixture_process.poll() is None:
                fixture_process.stdin.close()
                fixture_process.terminate()
                try:
                    fixture_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    fixture_process.kill()
            subprocess.run(['docker', 'stop', '--time', '1', worker],
                           capture_output=True, check=False)
            subprocess.run(['docker', 'rm', '-f', fixture, db],
                           capture_output=True, check=False)
            if lab_connected:
                subprocess.run(['docker', 'network', 'disconnect', '-f', vnet, LAB],
                               capture_output=True, check=False)
            if lab_started:
                subprocess.run(['docker', 'stop', '--time', '10', LAB],
                               capture_output=True, check=False)
            for network in reversed(networks):
                subprocess.run(['docker', 'network', 'rm', network],
                               capture_output=True, check=False)
            subprocess.run(['docker', 'update', '--memory', '8g',
                            '--memory-swap', '16g', LAB],
                           capture_output=True, check=False)
            subprocess.run(['docker', 'image', 'rm', test_image, pg_image],
                           capture_output=True, check=False)
            final = inspect()
            if (final['State']['Running'] or final['HostConfig']['Memory'] != 8 * 1024**3
                    or final['HostConfig']['MemorySwap'] != 16 * 1024**3):
                raise RuntimeError('Vertica lab cleanup verification failed')


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (OSError, ValueError, KeyError, RuntimeError,
            subprocess.SubprocessError) as error:
        print('P4 API Run staging refused: ' + str(error).splitlines()[0][:160],
              file=sys.stderr)
        raise SystemExit(1) from None
