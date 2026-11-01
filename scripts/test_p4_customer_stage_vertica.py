"""Approved P0 customer API Run through physical Hop staging and read-only oracle."""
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
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import p4_host_controller as controller
import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_stage_table as stage_table
import p4_runtime_staging as staging
from p4_verifier_probe import FLOOR_KIB, LAB, inspect, memory_kib
from p4_vertica_backup import stopped_lab
from p4_vertica_restore_check import source_backup
from test_p4_api_run_vertica import FixtureGate, line
from test_p4_runtime_api_run_vertica import (
    RunBridge,
    _count,
    _idle_platform,
    fixture_stage_tables,
)

ROOT = Path(__file__).resolve().parents[1]
START_RESERVE_KIB = 13 * 1024 * 1024 // 2


def run(manifest_path, fmt):
    if fmt not in {'CSV', 'XLSX'}:
        raise RuntimeError('P0 customer source format invalid')
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 physical customer test requires deployment checkout')
    backup, _ = source_backup(manifest_path)
    if (datetime.now(UTC) - datetime.fromisoformat(
            backup['created_at_utc'])).total_seconds() > 7200:
        raise RuntimeError('P4 customer stage requires fresh verified backup')
    stopped_lab()
    _idle_platform()
    if memory_kib() < START_RESERVE_KIB or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('P4 customer stage resource gate failed')
    if any(os.environ.get(flag) == 'enabled' for flag in (
            'ETL_AI_P4_RUN_ISSUANCE', 'ETL_AI_P4_QUEUE_BINDING',
            'ETL_AI_P4_WRITE_INTENT', 'ETL_AI_P4_RECONCILE_OBSERVER')):
        raise RuntimeError('P4 customer stage refuses live dispatch flags')
    roles.command(['docker', 'image', 'inspect', staging.IMAGE])
    prefix = 'etl-ai-p4-customer-' + os.urandom(5).hex()
    pgnet, vnet = prefix + '-pg', prefix + '-vertica'
    db, fixture = prefix + '-db', prefix + '-fixture'
    test_image, pg_image = prefix + '-test-image', prefix + '-pg-image'
    networks = []
    lab_started = lab_connected = False
    fixture_process = None
    ready = None
    stage_name = None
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
            raise RuntimeError('P4 customer stage memory floor breached')

    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-customer-') as temporary:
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
                test_image, 'python', 'tests/p4_customer_stage_fixture.py', fmt],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1)
            ready = line(fixture_process, 180)['ready']
            if (ready['format'] != fmt or
                    not re.fullmatch(r'[0-9a-f-]{36}', ready['run_id']) or
                    not re.fullmatch(r'[0-9a-f-]{36}', ready['task_id']) or
                    memory_kib() < START_RESERVE_KIB):
                raise RuntimeError('isolated customer Run scope or reserve invalid')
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
                    raise RuntimeError('P4 customer startup reserve low')
                if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                    break
                time.sleep(1)
            else:
                raise RuntimeError('P4 customer Vertica lab not healthy')
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                physical_stage = roles.admin("SELECT COUNT(*) FROM v_catalog.tables "
                    "WHERE table_schema='etl_ai_p4_stage';")
                if (fixture_stage_tables(db, 'p4_customer_stage') or
                        physical_stage != '0' or
                        any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 customer physical baseline not empty')
                schema.verify_grants(())
                bridge = RunBridge(fixture, ready)
                gate = FixtureGate(db, 'p4_customer_stage')

                def provision(scope, envelope, members, check):
                    nonlocal stage_name
                    stage_name = envelope['manifest']['staging_table']
                    return stage_table.provision(scope, envelope, members, check)

                def stage(scope, envelope, members, check):
                    return staging.stage(vnet, scope, envelope, members, check)

                with patch.object(schema, 'expected_stage_tables',
                                  lambda: fixture_stage_tables(
                                      db, 'p4_customer_stage')):
                    result = controller.run_one(bridge, gate, provision, stage,
                                                stage_only=True)
                pulse()
                if (not result['claimed'] or result['run_id'] != ready['run_id'] or
                        result['publication_attempt'] != 'NOT_RESERVED' or
                        result['independent_verification'] != 'PASS' or
                        result['external_result'] != 'UNKNOWN' or
                        result['automatic_replay'] is not False or
                        result['heartbeat_count'] < 1 or
                        _count(schema.STAGE + '.' + stage_name) != 2 or
                        any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 customer physical stage oracle failed')
                fixture_process.stdin.write(json.dumps({
                    'command': 'done', 'task_id': ready['task_id']}) + '\n')
                fixture_process.stdin.flush()
                verified = line(fixture_process, 30)['verified']
                fixture_process.wait(timeout=30)
                if (fixture_process.returncode != 0 or
                        verified['run_id'] != ready['run_id'] or
                        verified['task_id'] != ready['task_id'] or
                        verified['stage'] != 'INDEPENDENT_PASS' or
                        verified['rows'] != 2 or
                        verified['publication_attempts'] != 0 or
                        verified['final_receipts'] != 0):
                    raise RuntimeError('P4 customer PostgreSQL receipt invalid')
                roles.admin('DROP TABLE ' + schema.STAGE + '.' + stage_name + ';',
                            private_sql=True)
                if (roles.admin("SELECT COUNT(*) FROM v_catalog.tables "
                     "WHERE table_schema='etl_ai_p4_stage';") != '0' or
                        stage_table._grant_rows(stage_name) or
                        any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 customer physical cleanup failed')
                schema.verify_grants(())
                clean = True
                return {'status': 'P4_CUSTOMER_STAGE_PASS', 'format': fmt,
                        'run_id': ready['run_id'], 'task_id': ready['task_id'],
                        'grant': 'CONSUMED', 'staging_rows': 2,
                        'verifier': 'INDEPENDENT_PASS', 'final_rows': 0,
                        'ledger_rows': 0, 'publication_attempts': 0,
                        'automatic_replay': False, 'cleanup': 'VERIFIED',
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
            if (final_state['State']['Running'] or
                    final_state['HostConfig']['Memory'] != 8 * 1024**3 or
                    final_state['HostConfig']['MemorySwap'] != 16 * 1024**3):
                raise RuntimeError('P4 customer lab cleanup failed')
            if not clean:
                print('P4 customer stage failure scene retained in Vertica',
                      file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--format', choices=('CSV', 'XLSX'), required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.manifest, args.format), sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError,
            subprocess.SubprocessError) as error:
        print('P4 customer stage refused: ' + str(error).splitlines()[0][:180],
              file=sys.stderr)
        raise SystemExit(1) from None
