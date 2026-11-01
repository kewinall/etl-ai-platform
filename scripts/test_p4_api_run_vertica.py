"""API-created synthetic Run through one bounded Hop staging and verifier.

Uses isolated PostgreSQL, the stopped P0 lab at temporary 6 GiB, and only
the authorized trial runner/verifier credentials. Live dispatch stays paused.
"""
import hashlib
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import p4_execution_gate as gate_sql
import p4_final_ledger
import p4_host_controller as host_controller
import p4_reconciliation_host
from p4_verifier_probe import FLOOR_KIB, IMAGE, LAB, inspect, memory_kib
from test_p4_staging_vertica import admin, command, credential, p0_final_counts

ROOT = Path(__file__).resolve().parents[1]
RUN_VERIFIER_SHA256 = '69830e5a05a44ca8e9946d6ff7fa138d1103c684d6ab0b94aecbc124e86312ca'
START_RESERVE_KIB = 13 * 1024 * 1024 // 2  # 6.5 GiB; 3 GiB floor is enforced live.


def line(process, timeout):
    if not select.select([process.stdout], [], [], timeout)[0]:
        raise RuntimeError('API Run fixture did not answer')
    raw = process.stdout.readline()
    if not raw:
        diagnostic = process.stderr.read() if process.poll() is not None else ''
        kinds = re.findall(r'^([A-Za-z_]+(?:Error|Exception)):', diagnostic,
                           re.MULTILINE)
        kind = kinds[-1] if kinds else 'unknown'
        locations = re.findall(r'File "([^"]+)", line (\d+)', diagnostic)
        location = locations[-1] if locations else ('unknown', '0')
        raise RuntimeError('API Run fixture stopped early (' + kind + ' at '
                           + location[0].rsplit('/', 1)[-1] + ':' + location[1] + ')')
    return json.loads(raw)


def wait_log(container, marker, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run(['docker', 'logs', container],
                                capture_output=True, check=False)
        if result.returncode == 0 and marker.encode() in result.stdout:
            return
        time.sleep(0.2)
    raise RuntimeError('isolated P4 transaction marker unavailable')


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
    if hashlib.sha256((ROOT / 'scripts/P4RunVerifier.java').read_bytes()).hexdigest() != (
            RUN_VERIFIER_SHA256):
        raise RuntimeError('fixed P4 Run verifier source changed')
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


class FixtureBridge(host_controller.DockerBridge):
    """Run the production bridge inside the independent test API container."""

    def __init__(self, container, ready):
        self.container = container
        self.ready = ready

    def _command_prefix(self):
        return ['docker', 'exec', '-i',
                '-e', 'ETL_AI_DATABASE_URL=' + self.ready['database_url'],
                '-e', 'ETL_AI_IDENTITY_KEY_FILE=' + self.ready['identity_key_file'],
                self.container]

    def claim(self):
        self.claimed = super().claim()
        return self.claimed


class FixtureGate:
    """Apply the same lease/approval SQL to the isolated PostgreSQL schema."""

    def __init__(self, db, schema_name='p4_run_recovery'):
        self.db = db
        if schema_name not in {'p4_run_recovery', 'p4_customer_stage',
                               'p4_decimal_stage'}:
            raise ValueError('isolated P4 fixture schema invalid')
        self.schema_name = schema_name

    def _binding(self, task_id, worker_id, epoch, lease, phase):
        query = gate_sql.task_binding_sql(task_id, worker_id, epoch, lease, phase)
        result = command(['docker', 'exec',
                          '-e', 'PGOPTIONS=-csearch_path=' + self.schema_name,
                          self.db, 'psql', '-X', '-q', '-A', '-t', '-v',
                          'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'etl_ai_test',
                          '-c', query], timeout=20)
        if not result.stdout.strip():
            raise RuntimeError('isolated P4 task gate denied')
        return json.loads(result.stdout)

    def check_task(self, task_id, worker_id, epoch, lease):
        return {'result': 'P4_TASK_BOUND_CHECK_PASS',
                'write_authorized': False,
                **self._binding(task_id, worker_id, epoch, lease, 'ISSUED')}

    def check_started_task(self, task_id, worker_id, epoch, lease):
        return {'result': 'P4_STAGING_BOUND_CHECK_PASS',
                'write_authorized': False,
                **self._binding(task_id, worker_id, epoch, lease, 'STAGING_STARTED')}


def run():
    state = inspect()
    if (state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('Vertica lab must be stopped at original limits')
    if memory_kib() < START_RESERVE_KIB or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('host resource preflight failed')
    command(['docker', 'image', 'inspect', IMAGE])
    prefix = 'etl-ai-p4-api-' + secrets.token_hex(5)
    pgnet, vnet = prefix + '-pg', prefix + '-vertica'
    db, fixture, worker = prefix + '-db', prefix + '-fixture', prefix + '-worker'
    test_image, pg_image = prefix + '-test-image', prefix + '-pg-image'
    networks = []
    lab_started = lab_connected = False
    fixture_process = None
    ready = None
    table = None
    created_table = False
    created_physical = []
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
                if ready is not None:
                    subprocess.run(['docker', 'stop', '--time', '1',
                                    p4_final_ledger.writer_container_name(
                                        ready['task_id'])],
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
                '-e', 'ETL_AI_P4_RUN_ISSUANCE=enabled',
                '-e', 'ETL_AI_P4_QUEUE_BINDING=enabled',
                '-e', 'ETL_AI_P4_WORKER_ENABLED=enabled',
                '-e', 'ETL_AI_P4_WRITE_INTENT=enabled',
                '-e', 'ETL_AI_P4_STAGING_PREPARE=enabled',
                '-e', 'ETL_AI_P4_STAGE_RECEIPT=enabled',
                '-e', 'ETL_AI_P4_PUBLICATION_ATTEMPT=enabled',
                '-e', 'ETL_AI_P4_FINAL_RECEIPT=enabled',
                '-e', 'ETL_AI_P4_RECONCILE_OBSERVER=enabled',
                test_image, 'python', 'tests/p4_run_recovery_fixture.py',
                'serve-controller'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1)
            ready = line(fixture_process, 180)['ready']
            if memory_kib() < START_RESERVE_KIB:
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
                bridge = FixtureBridge(fixture, ready)
                gate = FixtureGate(db)
                observed = {}

                def provision(scope, envelope, members, pulse):
                    nonlocal table, created_table
                    pulse()
                    manifest = envelope['manifest']
                    if (scope['run_id'] != ready['run_id'] or
                            scope['task_id'] != ready['task_id'] or
                            [item['source_row_count'] for item in
                             manifest['source_bindings']] != [1]):
                        raise RuntimeError('API Run source or task scope mismatch')
                    table = manifest['staging_table']
                    folder = root / 'worker-bundle'
                    folder.mkdir(mode=0o700)
                    for name, content in members.items():
                        target = folder / name
                        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT |
                                             os.O_EXCL | os.O_NOFOLLOW, 0o600)
                        with os.fdopen(descriptor, 'wb') as output:
                            output.write(content)
                    columns = ','.join(item['staging_column'] + ' VARCHAR(4000)'
                                       for item in manifest['staging_columns'])
                    admin('CREATE SCHEMA IF NOT EXISTS etl_ai_p4_trial;\n'
                          'GRANT USAGE ON SCHEMA etl_ai_p4_trial TO '
                          'etl_ai_p0_runner, etl_ai_p0_verifier;')
                    admin(f'CREATE TABLE etl_ai_p4_trial.{table} ({columns});')
                    created_table = True
                    admin(f'GRANT SELECT, INSERT ON etl_ai_p4_trial.{table} TO etl_ai_p0_runner;\n'
                          f'GRANT SELECT ON etl_ai_p4_trial.{table} TO etl_ai_p0_verifier;')
                    if admin("SELECT COUNT(*) FROM v_catalog.schemata WHERE schema_name='synthetic';") != '0':
                        raise RuntimeError('synthetic trial schema is not empty/isolated')
                    admin('CREATE SCHEMA synthetic;')
                    created_physical.append('SCHEMA synthetic')
                    admin('''CREATE TABLE synthetic.copied (
                        id VARCHAR(4000), amount NUMERIC(18,2),
                        _etl_batch_key VARCHAR(100) NOT NULL,
                        _etl_run_id VARCHAR(100) NOT NULL,
                        _etl_row_seq INT NOT NULL,
                        PRIMARY KEY (_etl_batch_key,_etl_row_seq) ENABLED);''')
                    created_physical.append('TABLE synthetic.copied')
                    admin('''CREATE TABLE etl_ai_p4_trial.write_guard (
                        scope VARCHAR(200) NOT NULL PRIMARY KEY ENABLED,
                        generation INT NOT NULL);''')
                    created_physical.append('TABLE etl_ai_p4_trial.write_guard')
                    admin("INSERT INTO etl_ai_p4_trial.write_guard "
                          "VALUES ('synthetic.copied',0); COMMIT;")
                    guard_rows = admin("SELECT COUNT(*) FROM etl_ai_p4_trial.write_guard "
                                       "WHERE scope='synthetic.copied';")
                    if guard_rows != '1':
                        raise RuntimeError('P4 guard row missing after provisioning: '
                                           + repr(guard_rows)[:80])
                    admin('''CREATE TABLE etl_ai_p4_trial.batch_ledger (
                        batch_key VARCHAR(100) NOT NULL PRIMARY KEY ENABLED,
                        scope_key VARCHAR(64) NOT NULL UNIQUE ENABLED,
                        run_id VARCHAR(100) NOT NULL,
                        row_count INT NOT NULL);''')
                    created_physical.append('TABLE etl_ai_p4_trial.batch_ledger')
                    admin('''CREATE TABLE etl_ai_p4_trial.fenced_runs (
                        run_id VARCHAR(100) NOT NULL PRIMARY KEY ENABLED,
                        scope_key VARCHAR(64) NOT NULL,
                        task_id VARCHAR(100) NOT NULL);''')
                    created_physical.append('TABLE etl_ai_p4_trial.fenced_runs')
                    admin('''GRANT USAGE ON SCHEMA synthetic TO
                        etl_ai_p0_runner,etl_ai_p0_verifier;
                        GRANT SELECT,INSERT ON synthetic.copied TO etl_ai_p0_runner;
                        GRANT SELECT ON synthetic.copied TO etl_ai_p0_verifier;
                        GRANT SELECT,UPDATE ON etl_ai_p4_trial.write_guard
                            TO etl_ai_p0_runner;
                        GRANT SELECT,INSERT ON etl_ai_p4_trial.batch_ledger
                            TO etl_ai_p0_runner;
                        GRANT SELECT ON etl_ai_p4_trial.batch_ledger
                            TO etl_ai_p0_verifier;
                        GRANT SELECT,INSERT ON etl_ai_p4_trial.fenced_runs
                            TO etl_ai_p0_runner;
                        GRANT SELECT ON etl_ai_p4_trial.fenced_runs
                            TO etl_ai_p0_verifier;''')
                    time.sleep(11)  # prove the controller heartbeat before the final Hop gate
                    pulse()

                def stage(scope, envelope, _members, pulse):
                    pulse()
                    hop = run_hop(vnet, root / 'worker-bundle', scope, worker)
                    pulse()
                    if violation.is_set():
                        raise RuntimeError('3 GiB memory floor breached')
                    checked = verify(vnet, table, worker)
                    pulse()
                    if (hop['hop_output_rows'] != checked['staging_rows'] or
                            p0_final_counts() != baseline):
                        raise RuntimeError('verifier rows or P0 final baseline changed')
                    observed.update(checked)
                    evidence = {
                        'profile': 'P4_RUN_SYNTHETIC_V1',
                        'run_id': scope['run_id'], 'task_id': scope['task_id'],
                        'epoch': scope['epoch'], 'intent_id': envelope['intent_id'],
                        'staging_manifest_digest': scope['staging_manifest_digest'],
                        'bound_hpl_sha256': scope['bound_hpl_sha256'],
                        'staging_table': table,
                        'hop_output_rows': hop['hop_output_rows'],
                        'verifier_rows': checked['staging_rows'],
                        'value_oracle': checked['value_oracle'],
                        'read_only': True, 'final_write': False,
                        'verifier_role': 'etl_ai_p0_verifier',
                        'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
                        'verifier_program_sha256': RUN_VERIFIER_SHA256,
                    }
                    return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
                            'epoch': scope['epoch'], 'final_write': False,
                            'independent_verification': checked['value_oracle'],
                            'evidence': evidence}

                def publish(scope, reservation, pulse):
                    pulse()
                    observed['contract'] = reservation['contract']
                    outcome = p4_final_ledger.publish_once(
                        vnet, worker, scope, reservation, credential, pulse)
                    pulse()
                    return outcome

                result = host_controller.run_one(bridge, gate, provision, stage,
                                                 publish=publish)
                if (not result['claimed'] or result['run_id'] != ready['run_id'] or
                        result['heartbeat_count'] < 1 or
                        result['independent_verification'] != 'PASS' or
                        result['publication_attempt'] != 'RESERVED' or
                        result['independent_final_verification'] != 'PASS' or
                        admin('SELECT COUNT(*) FROM synthetic.copied;') != '1' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '1' or
                        p0_final_counts() != baseline):
                    raise RuntimeError('API Run host controller result rejected')
                contract = observed['contract']
                writer_source = p4_final_ledger._fixed_source(
                    'P4FinalWriter.java', p4_final_ledger.WRITER_DIGEST)
                verifier_source = p4_final_ledger._fixed_source(
                    'P4FinalVerifier.java', p4_final_ledger.VERIFIER_DIGEST)
                password = credential('runner')
                try:
                    duplicate = p4_final_ledger._java(
                        vnet, worker, writer_source,
                        [contract['run_id'], contract['scope_key'],
                         contract['staging_table']], 'runner', password)
                    fault_run = str(uuid4())
                    fault_scope = 'f' * 64
                    rolled_back = p4_final_ledger._java(
                        vnet, worker, writer_source,
                        [fault_run, fault_scope, contract['staging_table'],
                         'ROLLBACK_BEFORE_LEDGER'], 'runner', password,
                        test_mode=True)
                finally:
                    password = b''
                password = credential('verifier')
                try:
                    absent = p4_final_ledger._java(
                        vnet, worker, verifier_source,
                        [fault_run, fault_scope], 'verifier', password)
                finally:
                    password = b''
                if (duplicate != {'status': 'ALREADY_PUBLISHED'} or
                        rolled_back != {'status': 'ROLLED_BACK_BEFORE_LEDGER'} or
                        absent != {'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                                   'ledger_rows': 0, 'read_only': True} or
                        admin('SELECT COUNT(*) FROM synthetic.copied;') != '1' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '1'):
                    raise RuntimeError('P4 T05 rollback or T06 duplicate oracle failed')
                race_scope = 'e' * 64
                race_runs = [str(uuid4()), str(uuid4())]

                def race(index):
                    secret = credential('runner')
                    try:
                        return p4_final_ledger._java(
                            vnet, worker + '-race-' + str(index), writer_source,
                            [race_runs[index], race_scope,
                             contract['staging_table'], 'HOLD_GUARD_1500'],
                            'runner', secret, test_mode=True)
                    finally:
                        secret = b''

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(race, range(2)))
                statuses = sorted(item.get('status') for item in outcomes)
                if (statuses != ['ALREADY_PUBLISHED', 'COMMIT_ACKNOWLEDGED'] or
                        admin('SELECT COUNT(*) FROM synthetic.copied;') != '2' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '2' or
                        admin("SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger "
                              "WHERE scope_key='" + race_scope + "';") != '1'):
                    raise RuntimeError('P4 T07 concurrent scope oracle failed')
                ack_proxy = worker + '-ack-proxy'
                ack_run, ack_scope = str(uuid4()), 'd' * 64
                command(['docker', 'run', '-d', '--pull=never', '--name', ack_proxy,
                         '--network', vnet, '--network-alias', 'ack-proxy',
                         '--read-only', '--user', '10001:10001',
                         '--memory', '128m', '--memory-swap', '128m',
                         '--cpus', '0.5', '--pids-limit', '32',
                         '--cap-drop', 'ALL',
                         '--security-opt', 'no-new-privileges:true',
                         '-v', f'{ROOT / "scripts/p4_commit_ack_proxy.py"}:/proxy.py:ro,z',
                         '--entrypoint', 'python3', IMAGE, '/proxy.py'])
                for _ in range(30):
                    proxy_logs = command(['docker', 'logs', ack_proxy]).stdout.decode()
                    if '"event": "ready"' in proxy_logs:
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError('P4 T08 ACK proxy did not become ready')
                password = credential('runner')
                try:
                    lost_ack = p4_final_ledger._java(
                        vnet, worker, writer_source,
                        [ack_run, ack_scope, contract['staging_table'],
                         'DROP_COMMIT_ACK'], 'runner', password, test_mode=True)
                finally:
                    password = b''
                command(['docker', 'wait', ack_proxy], timeout=80)
                proxy_events = [json.loads(item) for item in
                                command(['docker', 'logs', ack_proxy]).stdout.decode().splitlines()]
                password = credential('verifier')
                try:
                    ack_observed = p4_final_ledger._java(
                        vnet, worker, verifier_source,
                        [ack_run, ack_scope], 'verifier', password)
                finally:
                    password = b''
                password = credential('runner')
                ack_duplicate = None
                if ack_observed == {'status': 'VERIFIED_COMMITTED',
                                    'final_rows': 1, 'ledger_rows': 1,
                                    'read_only': True}:
                    try:
                        ack_duplicate = p4_final_ledger._java(
                            vnet, worker, writer_source,
                            [ack_run, ack_scope, contract['staging_table']],
                            'runner', password)
                    finally:
                        password = b''
                else:
                    password = b''
                final_count = admin('SELECT COUNT(*) FROM synthetic.copied;')
                ledger_count = admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;')
                if (lost_ack.get('status') != 'PROGRAM_FAILED' or
                        ack_observed != {'status': 'VERIFIED_COMMITTED',
                                         'final_rows': 1, 'ledger_rows': 1,
                                         'read_only': True} or
                        ack_duplicate != {'status': 'ALREADY_PUBLISHED'} or
                        not any(item.get('event') == 'client_commit_forwarded'
                                for item in proxy_events) or
                        not any(item.get('event') == 'server_response_suppressed'
                                for item in proxy_events) or
                        final_count != '3' or ledger_count != '3' or
                        p0_final_counts() != baseline):
                    print('P4_T08_DIAGNOSTIC|' + json.dumps({
                        'writer': lost_ack, 'verifier': ack_observed,
                        'duplicate': ack_duplicate, 'events': proxy_events,
                        'final_count': final_count,
                        'ledger_count': ledger_count}), file=sys.stderr)
                    raise RuntimeError('P4 T08 lost COMMIT ACK oracle failed')
                stale_scope = 'c' * 64
                old_run, new_run = str(uuid4()), str(uuid4())
                old_worker, new_worker = worker + '-stale-old', worker + '-stale-new'

                def stale_writer(name, run_id, fault):
                    secret = credential('runner')
                    try:
                        return p4_final_ledger._java(
                            vnet, name, writer_source,
                            [run_id, stale_scope, contract['staging_table'], fault],
                            'runner', secret, test_mode=True)
                    finally:
                        secret = b''

                with ThreadPoolExecutor(max_workers=2) as pool:
                    old_future = pool.submit(
                        stale_writer, old_worker, old_run, 'HOLD_AFTER_FINAL_30S')
                    try:
                        wait_log(old_worker, 'P4_HOLD_AFTER_FINAL_STARTED')
                        password = credential('verifier')
                        try:
                            old_uncommitted = p4_final_ledger._java(
                                vnet, worker, verifier_source,
                                [old_run, stale_scope], 'verifier', password)
                        finally:
                            password = b''
                        if (old_uncommitted != {
                                'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                                'ledger_rows': 0, 'read_only': True} or
                                admin('SELECT COUNT(*) FROM synthetic.copied;') != '3' or
                                admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '3'):
                            raise RuntimeError('P4 T09 uncommitted rows became visible')
                        new_future = pool.submit(
                            stale_writer, new_worker, new_run, 'WAIT_GUARD_MARKER')
                        wait_log(new_worker, 'P4_GUARD_WAIT_STARTED')
                        time.sleep(1.5)
                        if new_future.done():
                            raise RuntimeError('P4 T09 second writer bypassed live guard')
                    finally:
                        subprocess.run(['docker', 'stop', '--time', '1', old_worker],
                                       capture_output=True, check=False)
                    old_outcome = old_future.result(timeout=30)
                    new_outcome = new_future.result(timeout=30)
                password = credential('verifier')
                try:
                    old_scope_conflict = p4_final_ledger._java(
                        vnet, worker, verifier_source,
                        [old_run, stale_scope], 'verifier', password)
                    new_committed = p4_final_ledger._java(
                        vnet, worker, verifier_source,
                        [new_run, stale_scope], 'verifier', password)
                finally:
                    password = b''
                if (old_outcome.get('status') != 'PROGRAM_FAILED' or
                        new_outcome != {'status': 'COMMIT_ACKNOWLEDGED'} or
                        old_scope_conflict.get('status') != 'PROGRAM_FAILED' or
                        admin("SELECT COUNT(*) FROM synthetic.copied WHERE "
                              "_etl_batch_key='" + old_run + "';") != '0' or
                        admin("SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger "
                              "WHERE batch_key='" + old_run + "';") != '0' or
                        new_committed != {'status': 'VERIFIED_COMMITTED',
                                          'final_rows': 1, 'ledger_rows': 1,
                                          'read_only': True} or
                        admin('SELECT COUNT(*) FROM synthetic.copied;') != '4' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '4' or
                        p0_final_counts() != baseline):
                    print('P4_T09_DIAGNOSTIC|' + json.dumps({
                        'old_writer': old_outcome, 'new_writer': new_outcome,
                        'old_scope': old_scope_conflict,
                        'new_scope': new_committed}), file=sys.stderr)
                    raise RuntimeError('P4 T09 physical stale transaction oracle failed')
                absent_run, absent_scope = str(uuid4()), 'b' * 64
                absent_task = str(uuid4())
                absent_old = worker + '-absent-old'
                absent_fencer = worker + '-absent-fencer'
                fence_source = p4_final_ledger._fixed_source(
                    'P4RunFence.java', p4_final_ledger.FENCE_DIGEST)
                absent_source = p4_final_ledger._fixed_source(
                    'P4AbsentVerifier.java', p4_final_ledger.ABSENT_DIGEST)

                def fenced_call(name, source, args, role, *, test_mode=False):
                    secret = credential(role)
                    try:
                        return p4_final_ledger._java(
                            vnet, name, source, args, role, secret,
                            test_mode=test_mode)
                    finally:
                        secret = b''

                absent_args = [absent_run, absent_scope, absent_task]
                before_fence = fenced_call(
                    worker, absent_source, absent_args, 'verifier')
                if before_fence.get('status') != 'PROGRAM_FAILED':
                    raise RuntimeError('P4 unfenced zero rows accepted as absence')
                with ThreadPoolExecutor(max_workers=2) as pool:
                    old_absent_future = pool.submit(
                        fenced_call, absent_old, writer_source,
                        [absent_run, absent_scope, contract['staging_table'],
                         'HOLD_AFTER_FINAL_30S'], 'runner', test_mode=True)
                    try:
                        wait_log(absent_old, 'P4_HOLD_AFTER_FINAL_STARTED')
                        fence_future = pool.submit(
                            fenced_call, absent_fencer, fence_source,
                            absent_args + ['WAIT_FENCE_MARKER'], 'runner',
                            test_mode=True)
                        wait_log(absent_fencer, 'P4_FENCE_WAIT_STARTED')
                        time.sleep(1.5)
                        if fence_future.done():
                            raise RuntimeError('P4 absence fence bypassed live writer')
                    finally:
                        subprocess.run(['docker', 'stop', '--time', '1', absent_old],
                                       capture_output=True, check=False)
                    old_absent = old_absent_future.result(timeout=30)
                    fence_result = fence_future.result(timeout=30)
                repeated_fence = fenced_call(
                    worker, fence_source, absent_args, 'runner')
                mismatched_fence = fenced_call(
                    worker, fence_source,
                    [absent_run, 'a' * 64, absent_task], 'runner')
                retry_fenced = fenced_call(
                    worker, writer_source,
                    [absent_run, absent_scope, contract['staging_table']],
                    'runner')
                verified_absent = fenced_call(
                    worker, absent_source, absent_args, 'verifier')
                if (old_absent.get('status') != 'PROGRAM_FAILED' or
                        fence_result != {'status': 'FENCE_COMMITTED'} or
                        repeated_fence != {'status': 'ALREADY_FENCED'} or
                        mismatched_fence.get('status') != 'PROGRAM_FAILED' or
                        retry_fenced != {'status': 'FENCED'} or
                        verified_absent != {
                            'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                            'ledger_rows': 0, 'fenced': True,
                            'read_only': True} or
                        admin('SELECT COUNT(*) FROM synthetic.copied;') != '4' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.batch_ledger;') != '4' or
                        admin('SELECT COUNT(*) FROM etl_ai_p4_trial.fenced_runs;') != '1' or
                        p0_final_counts() != baseline):
                    print('P4_ABSENT_DIAGNOSTIC|' + json.dumps({
                        'old': old_absent, 'fence': fence_result,
                        'repeat': repeated_fence, 'mismatch': mismatched_fence,
                        'retry': retry_fenced, 'verifier': verified_absent}),
                        file=sys.stderr)
                    raise RuntimeError('P4 physical absence fence oracle failed')
                host_scope = {
                    'profile': 'P4_RUN_SYNTHETIC_V1',
                    'project_id': str(uuid4()), 'run_id': absent_run,
                    'task_id': absent_task, 'epoch': 1,
                    'worker_id': str(uuid4()), 'request_id': str(uuid4()),
                    'intent_id': str(uuid4()), 'contract_digest': '2' * 64,
                    'scope_key': absent_scope, 'final_evidence_digest': None,
                    'staging_schema': 'etl_ai_p4_trial',
                }
                host_observations = []

                def host_bridge_call(_bridge, action, task_id, evidence=None):
                    if task_id != absent_task:
                        raise RuntimeError('P4 absent host task changed')
                    if action == 'scope' and evidence is None:
                        return host_scope
                    if action != 'observe' or evidence is None:
                        raise RuntimeError('P4 absent host bridge action invalid')
                    if (any(evidence.get(key) != value
                            for key, value in host_scope.items()
                            if key != 'staging_schema') or
                            evidence.get('verdict') != 'VERIFIED_ABSENT' or
                            evidence.get('fenced') is not True or
                            evidence.get('final_rows') != 0 or
                            evidence.get('ledger_rows') != 0):
                        raise RuntimeError('P4 absent host evidence invalid')
                    host_observations.append(evidence)
                    return {'status': 'VERIFIED_ABSENT',
                            'task_status': 'UNKNOWN',
                            'proof_id': str(uuid4()),
                            'evidence_digest': hashlib.sha256(json.dumps(
                                evidence, sort_keys=True, separators=(',', ':'),
                                ensure_ascii=False, allow_nan=False
                            ).encode()).hexdigest(),
                            'automatic_replay': False}

                fixed_absent_writer = p4_final_ledger.writer_container_name(
                    absent_task)
                command(['docker', 'create', '--name', fixed_absent_writer,
                         '--entrypoint', 'true', IMAGE])
                try:
                    with patch.object(p4_reconciliation_host, '_call',
                                      side_effect=host_bridge_call):
                        try:
                            p4_reconciliation_host.observe_absent(
                                bridge, absent_task, vnet,
                                lambda: credential('runner'),
                                lambda: credential('verifier'))
                        except RuntimeError as error:
                            if 'old final writer still exists' not in str(error):
                                raise
                        else:
                            raise RuntimeError('P4 absent host accepted old writer')
                finally:
                    command(['docker', 'rm', fixed_absent_writer])
                with patch.object(p4_reconciliation_host, '_call',
                                  side_effect=host_bridge_call):
                    host_absent = p4_reconciliation_host.observe_absent(
                        bridge, absent_task, vnet,
                        lambda: credential('runner'),
                        lambda: credential('verifier'))
                if (host_absent['status'] != 'VERIFIED_ABSENT' or
                        len(host_observations) != 1 or
                        host_observations[0]['fence_program_sha256'] !=
                        p4_final_ledger.FENCE_DIGEST or
                        host_observations[0]['verifier_program_sha256'] !=
                        p4_final_ledger.ABSENT_DIGEST or
                        p0_final_counts() != baseline):
                    raise RuntimeError('P4 host fenced absence proof rejected')
                fixture_process.stdin.write(json.dumps({
                    'command': 'done',
                    'task_id': bridge.claimed['id'],
                    'worker_id': bridge.claimed['worker_id'],
                    'epoch': bridge.claimed['epoch'],
                    'lease_token': bridge.claimed['lease_token'],
                }) + '\n')
                fixture_process.stdin.flush()
                reconciliation_ready = line(fixture_process, 20)['reconciliation_ready']
                if reconciliation_ready['task_id'] != ready['task_id']:
                    raise RuntimeError('P4 reconciliation request scope changed')
                fixed_writer = p4_final_ledger.writer_container_name(ready['task_id'])
                command(['docker', 'create', '--name', fixed_writer,
                         '--entrypoint', 'true', IMAGE])
                try:
                    try:
                        p4_reconciliation_host.observe_committed(
                            bridge, ready['task_id'], vnet,
                            lambda: credential('verifier'))
                    except RuntimeError as error:
                        if 'old final writer still exists' not in str(error):
                            raise
                    else:
                        raise RuntimeError('P4 observer accepted an existing old writer')
                finally:
                    command(['docker', 'rm', fixed_writer])
                with patch.object(p4_final_ledger, '_java', return_value={
                        'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                        'ledger_rows': 0, 'read_only': True}):
                    try:
                        p4_reconciliation_host.observe_committed(
                            bridge, ready['task_id'], vnet,
                            lambda: credential('verifier'))
                    except RuntimeError as error:
                        if 'retain UNKNOWN' not in str(error):
                            raise
                    else:
                        raise RuntimeError('P4 observer accepted absent external rows')
                proof = p4_reconciliation_host.observe_committed(
                    bridge, ready['task_id'], vnet,
                    lambda: credential('verifier'))
                fixture_process.stdin.write(json.dumps({
                    'command': 'observed',
                    'proof_id': proof['proof_id'],
                    'proof_digest': proof['evidence_digest']}) + '\n')
                fixture_process.stdin.flush()
                recovery = line(fixture_process, 20)
                if (recovery.get('grant_state') != 'CONSUMED' or
                        recovery.get('run_id') != ready['run_id'] or
                        recovery.get('task_id') != ready['task_id'] or
                        recovery.get('verification_digest') != result['evidence_digest'] or
                        recovery.get('publication_attempt_digest') !=
                        result['publication_contract_digest'] or
                        recovery.get('final_evidence_digest') !=
                        result['final_evidence_digest'] or
                        recovery.get('t09_stale_worker_fenced') != 'PASS' or
                        recovery.get('t09_new_hop_blocked') != 'PASS' or
                        recovery.get('t09_reobserved_committed') != 'PASS' or
                        recovery.get('t09_human_confirmed') != 'PASS' or
                        recovery.get('t09_slot_released_after_proof') != 'PASS' or
                        not re.fullmatch(r'[0-9a-f]{64}',
                                         recovery.get('publication_contract_digest', ''))):
                    raise RuntimeError('API Run persistent intent/attempt readback failed')
                fixture_process.wait(timeout=30)
                if fixture_process.returncode != 0:
                    raise RuntimeError('API Run fixture failed after Hop')
                return {'status': 'PASS', 'run_id': ready['run_id'],
                        'task_id': ready['task_id'], 'grant': 'CONSUMED',
                        'staging_rows': observed['staging_rows'],
                        'value_oracle': observed['value_oracle'],
                        'publication_contract_digest': recovery['publication_contract_digest'],
                        'publication_attempt': result['publication_attempt'],
                        'heartbeat_10s': result['heartbeat_count'],
                        'independent_final_verification': 'PASS',
                        'final_evidence_digest': result['final_evidence_digest'],
                        't05_rollback_before_ledger': 'PASS',
                        't06_duplicate_no_rewrite': 'PASS',
                        't07_concurrent_scope_guard': 'PASS',
                        't08_lost_commit_ack_no_rewrite': 'PASS',
                        't09_stale_worker_fenced': 'PASS',
                        't09_new_hop_blocked': 'PASS',
                        't09_physical_stale_transaction': 'PASS',
                        't09_reobserved_committed': 'PASS',
                        't09_human_confirmed': 'PASS',
                        't09_slot_released_after_proof': 'PASS',
                        't09_physical_absent_fence': 'PASS',
                        't09_stale_run_retry_fenced': 'PASS',
                        't09_host_absent_observation': 'PASS',
                        'final_write': True, 'external_result': 'UNKNOWN',
                        'p0_final_and_ledger_unchanged': True,
                        'minimum_available_gib': round(minimum / 1024**2, 2)}
            finally:
                stop_watch.set()
                watcher.join(timeout=3)
                for name in (worker, worker + '-race-0', worker + '-race-1',
                             worker + '-ack-proxy', worker + '-stale-old',
                             worker + '-stale-new', worker + '-absent-old',
                             worker + '-absent-fencer'):
                    subprocess.run(['docker', 'stop', '--time', '1', name],
                                   capture_output=True, check=False)
                if lab_started and inspect()['State']['Running'] and created_table:
                    for object_name in reversed(created_physical):
                        admin('DROP ' + object_name + ';')
                    admin(f'DROP TABLE etl_ai_p4_trial.{table};')
                    count = admin("SELECT COUNT(*) FROM v_catalog.tables WHERE "
                                  "table_schema='etl_ai_p4_trial' AND "
                                  f"table_name='{table}';")
                    remaining = admin("SELECT COUNT(*) FROM v_catalog.schemata "
                                      "WHERE schema_name='synthetic';")
                    if count != '0' or remaining != '0':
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
            if ready is not None:
                subprocess.run(['docker', 'stop', '--time', '1',
                                p4_final_ledger.writer_container_name(
                                    ready['task_id'])],
                               capture_output=True, check=False)
            subprocess.run(['docker', 'rm', '-f', worker + '-ack-proxy'],
                           capture_output=True, check=False)
            subprocess.run(['docker', 'stop', '--time', '1', worker + '-stale-old',
                            worker + '-stale-new'], capture_output=True,
                           check=False)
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
