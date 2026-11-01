"""One approved API Run through dedicated Hop, final and human reconciliation.

Runs the real application in isolated PostgreSQL against the stopped Vertica
lab under a fresh backup. Never enables live trial dispatch or P0 secrets.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import p4_final_ledger as final
import p4_host_controller as controller
import p4_reconciliation_host as reconciliation
import p4_runtime_final_ledger as runtime_final
import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_secrets as private
import p4_runtime_stage_table as stage_table
import p4_runtime_staging as staging
from p4_verifier_probe import FLOOR_KIB, IMAGE, LAB, inspect, memory_kib
from p4_vertica_backup import stopped_lab
from p4_vertica_restore_check import source_backup
from test_p4_api_run_vertica import FixtureBridge, FixtureGate, line, wait_log

ROOT = Path(__file__).resolve().parents[1]
START_RESERVE_KIB = 13 * 1024 * 1024 // 2


def fixture_stage_tables(db, schema_name='p4_run_recovery'):
    """Use the production row validator against the isolated PG fixture."""
    if schema_name not in {'p4_run_recovery', 'p4_customer_stage',
                           'p4_decimal_stage'}:
        raise ValueError('isolated P4 stage schema invalid')
    result = subprocess.run(
        ['docker', 'exec', '-e', 'PGOPTIONS=-csearch_path=' + schema_name,
         db, 'psql', '-X', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1',
         '-U', 'postgres', '-d', 'etl_ai_test', '-c', schema.STAGE_CATALOG_QUERY],
        capture_output=True, text=True, timeout=30, check=False)
    if result.returncode or len(result.stdout) > 4 * 1024 * 1024:
        raise RuntimeError('isolated P4 stage catalog unavailable')
    try:
        rows = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError('isolated P4 stage catalog malformed') from error
    return schema.stage_tables_from_rows(rows)


def _count(table):
    value = roles.admin('SELECT COUNT(*) FROM ' + table + ';')
    if not value.isdigit():
        raise RuntimeError('P4 runtime physical count malformed')
    return int(value)


def _idle_platform():
    query = ("SELECT paused::text||'|'||(SELECT COUNT(*) FROM queue_tasks "
             "WHERE status IN ('RUNNING','UNKNOWN'))::text FROM queue_control;")
    result = subprocess.run(
        ['docker', 'exec', 'etl-ai-trial-db-1', 'psql', '-X', '-q', '-A', '-t',
         '-v', 'ON_ERROR_STOP=1', '-U', 'etl_ai', '-d', 'etl_ai', '-c', query],
        capture_output=True, text=True, timeout=20, check=False)
    if result.returncode or result.stdout.strip() != 'true|0':
        raise RuntimeError('P4 integrated Run requires paused idle platform')


class RunBridge(FixtureBridge):
    def reserve(self, claim):
        self.reservation = super().reserve(claim)
        return self.reservation


def run(manifest_path, case='committed'):
    if case not in {'committed', 'absent', 'lost_ack'}:
        raise RuntimeError('P4 integrated Run case invalid')
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 integrated Run requires deployment checkout')
    backup, _ = source_backup(manifest_path)
    if (datetime.now(UTC) - datetime.fromisoformat(
            backup['created_at_utc'])).total_seconds() > 7200:
        raise RuntimeError('P4 integrated Run requires fresh verified backup')
    stopped_lab()
    _idle_platform()
    if memory_kib() < START_RESERVE_KIB or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('P4 integrated Run resource gate failed')
    if any(os.environ.get(flag) == 'enabled' for flag in (
            'ETL_AI_P4_RUN_ISSUANCE', 'ETL_AI_P4_QUEUE_BINDING',
            'ETL_AI_P4_WRITE_INTENT', 'ETL_AI_P4_RECONCILE_OBSERVER')):
        raise RuntimeError('P4 integrated Run refuses live dispatch flags')
    roles.command(['docker', 'image', 'inspect', staging.IMAGE])
    prefix = 'etl-ai-p4-runtime-api-' + os.urandom(5).hex()
    pgnet, vnet = prefix + '-pg', prefix + '-vertica'
    db, fixture = prefix + '-db', prefix + '-fixture'
    test_image, pg_image = prefix + '-test-image', prefix + '-pg-image'
    networks = []
    lab_started = lab_connected = False
    fixture_process = None
    ready = None
    stage_name = None
    result = None
    publication = None
    ack_proxy = prefix + '-ack-proxy'
    clean = False
    stop_watch = threading.Event()
    violation = threading.Event()
    minimum = memory_kib()

    def watch():
        nonlocal minimum
        while not stop_watch.wait(1):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB:
                violation.set()
                subprocess.run(['docker', 'stop', '--time', '1', LAB],
                               capture_output=True, check=False)
                return

    def pulse():
        if violation.is_set():
            raise RuntimeError('P4 integrated Run memory floor breached')

    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-runtime-api-') as temporary:
        root = Path(temporary)
        try:
            roles.command(['docker', 'build', '--pull=false', '-f',
                           'backend/Dockerfile.test', '-t', test_image,
                           'backend'], timeout=180)
            roles.command(['docker', 'build', '--pull=false', '-t', pg_image,
                           'database'], timeout=180)
            roles.command(['docker', 'network', 'create', '--internal', pgnet])
            networks.append(pgnet)
            roles.command(['docker', 'run', '-d', '--name', db, '--network', pgnet,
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
                '-e', 'ETL_AI_P4_RUNTIME_STAGE=enabled',
                '-e', 'ETL_AI_P4_WRITE_INTENT=enabled',
                '-e', 'ETL_AI_P4_STAGING_PREPARE=enabled',
                '-e', 'ETL_AI_P4_STAGE_RECEIPT=enabled',
                '-e', 'ETL_AI_P4_PUBLICATION_ATTEMPT=enabled',
                '-e', 'ETL_AI_P4_FINAL_RECEIPT=enabled',
                '-e', 'ETL_AI_P4_RECONCILE_OBSERVER=enabled',
                test_image, 'python', 'tests/p4_run_recovery_fixture.py',
                ('serve-controller-runtime-absent' if case == 'absent' else
                 'serve-controller-runtime')],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1)
            ready = line(fixture_process, 180)['ready']
            if (not re.fullmatch(r'[0-9a-f-]{36}', ready['run_id'])
                    or not re.fullmatch(r'[0-9a-f-]{36}', ready['task_id'])
                    or memory_kib() < START_RESERVE_KIB):
                raise RuntimeError('isolated P4 Run scope or resource invalid')
            roles.command(['docker', 'update', '--memory', '6g', '--memory-swap',
                           '6g', LAB])
            roles.command(['docker', 'network', 'create', '--internal', vnet])
            networks.append(vnet)
            roles.command(['docker', 'start', LAB], timeout=90)
            lab_started = True
            roles.command(['docker', 'network', 'connect', '--alias', LAB, vnet, LAB])
            lab_connected = True
            for _ in range(90):
                minimum = min(minimum, memory_kib())
                if minimum < FLOOR_KIB + 512 * 1024:
                    raise RuntimeError('P4 integrated Run startup reserve low')
                if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                    break
                time.sleep(1)
            else:
                raise RuntimeError('P4 integrated Run lab not healthy')
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                if (fixture_stage_tables(db)
                        or any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 integrated Run baseline not empty')
                generation = roles.admin('SELECT generation FROM ' + schema.RUNTIME +
                                         ".write_guard WHERE scope='etl_ai_p4_synthetic.copied';")
                if not generation.isdigit():
                    raise RuntimeError('P4 integrated Run guard invalid')
                bridge = RunBridge(fixture, ready)
                gate = FixtureGate(db)

                def provision(scope, envelope, members, check):
                    nonlocal stage_name
                    stage_name = envelope['manifest']['staging_table']
                    return stage_table.provision(scope, envelope, members, check)

                def stage(scope, envelope, members, check):
                    return staging.stage(vnet, scope, envelope, members, check)

                def publish(scope, reservation, check):
                    nonlocal publication
                    if case != 'lost_ack':
                        publication = runtime_final.publish_once(
                            vnet, scope, reservation, check)
                        return publication
                    roles.command([
                        'docker', 'run', '-d', '--pull=never', '--name', ack_proxy,
                        '--network', vnet, '--network-alias', 'ack-proxy',
                        '--read-only', '--user', '10001:10001',
                        '--memory', '128m', '--memory-swap', '128m',
                        '--cpus', '0.5', '--pids-limit', '32', '--cap-drop', 'ALL',
                        '--security-opt', 'no-new-privileges:true',
                        '-v', f'{ROOT / "scripts/p4_commit_ack_proxy.py"}:/proxy.py:ro,z',
                        '--entrypoint', 'python3', IMAGE, '/proxy.py'])
                    wait_log(ack_proxy, '"event": "ready"', 30)
                    original_java = final._java

                    def lost_ack_java(network, name, source, args, role, password,
                                      *, test_mode=False):
                        if (role == 'runner' and
                                source.name == 'P4RuntimeFinalWriter.java'):
                            return original_java(network, name, source,
                                                 [*args, 'DROP_COMMIT_ACK'], role,
                                                 password, test_mode=True)
                        return original_java(network, name, source, args, role,
                                             password, test_mode=test_mode)

                    with patch.object(final, '_java', lost_ack_java):
                        publication = runtime_final.publish_once(
                            vnet, scope, reservation, check)
                    roles.command(['docker', 'wait', ack_proxy], timeout=80)
                    events = [json.loads(item) for item in
                              roles.command(['docker', 'logs', ack_proxy])
                              .stdout.decode().splitlines()]
                    if (publication['writer_ack'] != 'UNKNOWN'
                            or publication['independent_final_verification'] != 'PASS'
                            or not any(item.get('event') == 'client_commit_forwarded'
                                       for item in events)
                            or not any(item.get('event') == 'server_response_suppressed'
                                       for item in events)):
                        raise RuntimeError('P4 runtime lost ACK oracle failed')
                    return publication

                with patch.object(schema, 'expected_stage_tables',
                                  lambda: fixture_stage_tables(db)):
                    result = controller.run_one(bridge, gate, provision, stage,
                                                publish=publish if case != 'absent' else None)
                    pulse()
                    expected_rows = 0 if case == 'absent' else 1
                    if (not result['claimed'] or result['run_id'] != ready['run_id']
                            or result['publication_attempt'] != 'RESERVED'
                            or result['independent_verification'] != 'PASS'
                            or result.get('independent_final_verification') !=
                            ('PASS' if case != 'absent' else None)
                            or result['external_result'] != 'UNKNOWN'
                            or result['automatic_replay'] is not False
                            or result['heartbeat_count'] < 1
                            or _count(schema.RUNTIME + '.batch_ledger') != expected_rows
                            or _count(schema.TARGET + '.copied') != expected_rows
                            or _count(schema.RUNTIME + '.fenced_runs') != 0):
                        raise RuntimeError('P4 integrated runtime Run oracle failed')
                    if case == 'absent':
                        contract = bridge.reservation['contract']
                        writer = final._fixed_source('P4RuntimeFinalWriter.java',
                                                     runtime_final.WRITER_DIGEST)
                        writer_name = final.writer_container_name(ready['task_id'])

                        def interrupted_writer():
                            password = private.read('runner')
                            try:
                                return final._java(vnet, writer_name, writer,
                                                   [ready['run_id'], contract['scope_key'],
                                                    stage_name, 'HOLD_AFTER_FINAL_30S'],
                                                   'runner', password, test_mode=True)
                            finally:
                                password = b''

                        with ThreadPoolExecutor(max_workers=1) as pool:
                            old = pool.submit(interrupted_writer)
                            try:
                                wait_log(writer_name, 'P4_HOLD_AFTER_FINAL_STARTED', 30)
                            finally:
                                subprocess.run(['docker', 'stop', '--time', '1', writer_name],
                                               capture_output=True, check=False)
                            old_result = old.result(timeout=30)
                        if (old_result.get('status') != 'PROGRAM_FAILED'
                                or _count(schema.RUNTIME + '.batch_ledger') != 0
                                or _count(schema.TARGET + '.copied') != 0):
                            raise RuntimeError('P4 interrupted writer did not roll back')
                    fixture_process.stdin.write(json.dumps({
                        'command': 'done', 'task_id': bridge.claimed['id'],
                        'worker_id': bridge.claimed['worker_id'],
                        'epoch': bridge.claimed['epoch'],
                        'lease_token': bridge.claimed['lease_token']}) + '\n')
                    fixture_process.stdin.flush()
                    request = line(fixture_process, 20)['reconciliation_ready']
                    if request['task_id'] != ready['task_id']:
                        raise RuntimeError('P4 runtime reconciliation request changed')
                    forbidden = lambda: (_ for _ in ()).throw(
                        RuntimeError('P0 verifier credential must not be read'))
                    proof = (reconciliation.observe_absent(
                        bridge, ready['task_id'], vnet, forbidden, forbidden)
                        if case == 'absent' else reconciliation.observe_committed(
                            bridge, ready['task_id'], vnet, forbidden))
                    fixture_process.stdin.write(json.dumps({
                        'command': 'observed', 'proof_id': proof['proof_id'],
                        'proof_digest': proof['evidence_digest']}) + '\n')
                    fixture_process.stdin.flush()
                    recovery = line(fixture_process, 30)
                    fixture_process.wait(timeout=30)
                    if (fixture_process.returncode != 0
                            or recovery.get('run_id') != ready['run_id']
                            or recovery.get('task_id') != ready['task_id']
                            or recovery.get('task_status') !=
                            ('FAILED' if case == 'absent' else 'SUCCEEDED')
                            or recovery.get('grant_state') != 'CONSUMED'
                            or recovery.get('publication_attempt_digest') !=
                            result['publication_contract_digest']
                            or recovery.get('final_evidence_digest') !=
                            result.get('final_evidence_digest')
                            or recovery.get('t09_stale_worker_fenced') != 'PASS'
                            or recovery.get('t09_new_hop_blocked') != 'PASS'
                            or recovery.get('t09_reobserved_' +
                                            ('absent' if case == 'absent' else
                                             'committed')) != 'PASS'
                            or recovery.get('t09_human_confirmed') != 'PASS'
                            or recovery.get('t09_slot_released_after_proof') != 'PASS'):
                        raise RuntimeError('P4 runtime Run persistence/confirmation failed')
                    if case == 'lost_ack':
                        password = private.read('runner')
                        try:
                            duplicate = final._java(
                                vnet, final.writer_container_name(ready['task_id']),
                                final._fixed_source('P4RuntimeFinalWriter.java',
                                                    runtime_final.WRITER_DIGEST),
                                [ready['run_id'], publication['evidence']['scope_key'],
                                 stage_name], 'runner', password)
                        finally:
                            password = b''
                        if (duplicate != {'status': 'ALREADY_PUBLISHED'}
                                or _count(schema.TARGET + '.copied') != 1
                                or _count(schema.RUNTIME + '.batch_ledger') != 1):
                            raise RuntimeError('P4 lost ACK caused duplicate write')
                    if case == 'absent':
                        password = private.read('runner')
                        try:
                            retry = final._java(vnet, writer_name, writer,
                                                [ready['run_id'], contract['scope_key'],
                                                 stage_name], 'runner', password)
                        finally:
                            password = b''
                        if (retry != {'status': 'FENCED'}
                                or _count(schema.RUNTIME + '.fenced_runs') != 1):
                            raise RuntimeError('P4 stale writer retry was not fenced')
                pulse()
                table = schema.STAGE + '.' + stage_name
                run_id = ready['run_id']
                if (_count(table) != 1
                        or (_count(schema.TARGET + '.copied') != expected_rows)
                        or (_count(schema.RUNTIME + '.batch_ledger') != expected_rows)):
                    raise RuntimeError('P4 runtime final row oracle failed')
                if (case != 'absent' and
                        roles.admin('SELECT id||\'|\'||amount FROM ' +
                                    schema.TARGET + '.copied WHERE '
                                    "_etl_batch_key='" + run_id + "';") !=
                        '001|10.25'):
                    raise RuntimeError('P4 runtime exact row oracle failed')
                if case != 'absent':
                    roles.admin("DELETE FROM " + schema.TARGET + ".copied WHERE "
                                "_etl_batch_key='" + run_id + "'; COMMIT;", private_sql=True)
                    roles.admin("DELETE FROM " + schema.RUNTIME + ".batch_ledger WHERE "
                                "batch_key='" + run_id + "'; COMMIT;", private_sql=True)
                else:
                    roles.admin("DELETE FROM " + schema.RUNTIME + ".fenced_runs WHERE "
                                "run_id='" + run_id + "'; COMMIT;", private_sql=True)
                roles.admin('DROP TABLE ' + table + ';', private_sql=True)
                roles.admin('UPDATE ' + schema.RUNTIME + '.write_guard SET generation=' +
                            generation + " WHERE scope='etl_ai_p4_synthetic.copied'; COMMIT;",
                            private_sql=True)
                if (any(_count(name) for name in (
                        schema.RUNTIME + '.batch_ledger', schema.TARGET + '.copied',
                        schema.CUSTOMER_TARGET + '.region_counts',
                        schema.RUNTIME + '.fenced_runs'))
                        or roles.admin('SELECT generation FROM ' + schema.RUNTIME +
                                       ".write_guard WHERE scope='etl_ai_p4_synthetic.copied';")
                        != generation
                        or roles.admin("SELECT COUNT(*) FROM v_catalog.tables WHERE "
                                       "table_schema='" + schema.STAGE +
                                       "' AND table_name='" + stage_name + "';") != '0'
                        or stage_table._grant_rows(stage_name)):
                    raise RuntimeError('P4 integrated Run physical cleanup failed')
                schema.verify_grants(())
                clean = True
                return {'status': ('P4_RUNTIME_API_ABSENT_PASS' if case == 'absent'
                                   else 'P4_RUNTIME_API_LOST_ACK_PASS'
                                   if case == 'lost_ack' else 'P4_RUNTIME_API_RUN_PASS'),
                        'run_id': ready['run_id'], 'task_id': ready['task_id'],
                        'grant': 'CONSUMED', 'stage': 'HOP_VERIFIED',
                        'final': ('VERIFIED_ABSENT' if case == 'absent' else
                                  'VERIFIED_COMMITTED'),
                        'reconciliation': 'HUMAN_CONFIRMED',
                        'stale_worker': 'FENCED', 'slot_release': 'AFTER_PROOF',
                        'commit_ack': ('LOST' if case == 'lost_ack' else
                                       'NONE' if case == 'absent' else 'RECEIVED'),
                        'cleanup': 'VERIFIED', 'automatic_replay': False,
                        'p0_roles_used': False,
                        'minimum_available_gib': round(minimum / 1024**2, 2),
                        'source_backup_id': backup['id']}
            finally:
                stop_watch.set()
                watcher.join(timeout=3)
        finally:
            stop_watch.set()
            if fixture_process and fixture_process.poll() is None:
                fixture_process.stdin.close()
                fixture_process.terminate()
                try:
                    fixture_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    fixture_process.kill()
            if ready is not None:
                subprocess.run(['docker', 'stop', '--time', '1',
                                final.writer_container_name(ready['task_id'])],
                               capture_output=True, check=False)
            subprocess.run(['docker', 'rm', '-f', ack_proxy],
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
            final_state = inspect()
            if (final_state['State']['Running']
                    or final_state['HostConfig']['Memory'] != 8 * 1024**3
                    or final_state['HostConfig']['MemorySwap'] != 16 * 1024**3):
                raise RuntimeError('P4 integrated Run lab cleanup failed')
            if not clean:
                print('P4 integrated Run failure scene retained in runtime tables',
                      file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--case', choices=('committed', 'absent', 'lost_ack'),
                        default='committed')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.manifest, args.case), sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError,
            subprocess.SubprocessError) as error:
        print('P4 integrated Run refused: ' + str(error).splitlines()[0][:180],
              file=sys.stderr)
        raise SystemExit(1) from None
