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

import p4_final_ledger as final
import p4_host_controller as controller
import p4_reconciliation_host as reconciliation
import p4_runtime_final_ledger as final_ledger
import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_secrets as private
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
# The lab is capped at 6 GiB, and its observed additional host use is much
# lower. Reserve 6 GiB before starting; the live watcher still enforces the
# 3 GiB hard floor and the startup check requires another 512 MiB margin.
START_RESERVE_KIB = 6 * 1024 * 1024


def run(manifest_path, fmt, *, publish=False, decimal=False,
        false_oracle=False, zero=False):
    if fmt not in {'CSV', 'XLSX'}:
        raise RuntimeError('P0 customer source format invalid')
    if false_oracle and (decimal or publish):
        raise RuntimeError('P4 false oracle requires customer staging only')
    if zero and (not decimal or publish or false_oracle or fmt != 'CSV'):
        raise RuntimeError('P4 zero source requires decimal CSV staging only')
    source_kind = 'decimal' if decimal else 'customer'
    expected_stage_rows = 0 if zero else 5 if decimal else 2
    final_table = (schema.DECIMAL_TARGET + '.raw_rows' if decimal else
                   schema.CUSTOMER_TARGET + '.region_counts')
    guard_scope = final_table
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
    prefix = 'etl-ai-p4-' + source_kind + '-' + os.urandom(5).hex()
    pgnet, vnet = prefix + '-pg', prefix + '-vertica'
    db, fixture = prefix + '-db', prefix + '-fixture'
    test_image, pg_image = prefix + '-test-image', prefix + '-pg-image'
    networks = []
    lab_started = lab_connected = False
    fixture_process = None
    ready = None
    stage_name = None
    clean = False
    mutated = False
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

    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-' + source_kind + '-') as temporary:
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
                *(['-e', 'ETL_AI_P4_PUBLICATION_ATTEMPT=enabled',
                   '-e', 'ETL_AI_P4_FINAL_RECEIPT=enabled',
                   '-e', 'ETL_AI_P4_RECONCILE_OBSERVER=enabled'] if publish else
                  ['-e', 'ETL_AI_P4_PUBLICATION_ATTEMPT=enabled'] if zero else []),
                test_image, 'python', 'tests/p4_' + source_kind + '_stage_fixture.py',
                fmt, 'publish' if publish else 'negative' if false_oracle else
                'zero' if zero else 'stage'],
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
                if (fixture_stage_tables(db, 'p4_' + source_kind + '_stage') or
                        physical_stage != '0' or
                        any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.DECIMAL_TARGET + '.raw_rows',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 customer physical baseline not empty')
                generation = roles.admin(
                    'SELECT generation FROM ' + schema.RUNTIME +
                    ".write_guard WHERE scope='" + guard_scope + "';")
                if not generation.isdigit():
                    raise RuntimeError('P4 customer guard baseline invalid')
                schema.verify_grants(())
                bridge = RunBridge(fixture, ready)
                gate = FixtureGate(db, 'p4_' + source_kind + '_stage')

                def provision(scope, envelope, members, check):
                    nonlocal stage_name
                    stage_name = envelope['manifest']['staging_table']
                    return stage_table.provision(scope, envelope, members, check)

                def stage(scope, envelope, members, check):
                    nonlocal mutated
                    if not false_oracle:
                        return staging.stage(vnet, scope, envelope, members, check)
                    original = staging._container

                    def alter_after_hop(args, password, *, timeout):
                        nonlocal mutated
                        result = original(args, password, timeout=timeout)
                        if '/runner.py' in args:
                            if mutated:
                                raise RuntimeError('P4 false oracle mutation repeated')
                            roles.admin('UPDATE ' + schema.STAGE + '.' + stage_name +
                                        " SET c0002=2 WHERE c0001='北區'; COMMIT;",
                                        private_sql=True)
                            mutated = True
                        return result

                    with patch.object(staging, '_container', side_effect=alter_after_hop):
                        return staging.stage(vnet, scope, envelope, members, check)

                with patch.object(schema, 'expected_stage_tables',
                                  lambda: fixture_stage_tables(
                                      db, 'p4_' + source_kind + '_stage')):
                    try:
                        result = controller.run_one(
                            bridge, gate, provision, stage,
                            publish=(lambda scope, reservation, check:
                                     final_ledger.publish_once(vnet, scope, reservation,
                                                               check)) if publish else None,
                            stage_only=not publish)
                    except RuntimeError as failure:
                        if not false_oracle or str(failure) != (
                                'P4 runtime stage container failed; output withheld'):
                            raise
                        result = None
                pulse()
                if false_oracle:
                    wrong = roles.admin(
                        "SELECT c0001||'|'||CAST(c0002 AS INT) FROM " + schema.STAGE + '.' +
                        stage_name + ' ORDER BY c0001;')
                    if (not mutated or result is not None or
                            wrong.splitlines() != ['北區|2', '南區|2'] or
                            _count(schema.RUNTIME + '.batch_ledger') != 0 or
                            _count(schema.CUSTOMER_TARGET + '.region_counts') != 0 or
                            _count(schema.DECIMAL_TARGET + '.raw_rows') != 0):
                        raise RuntimeError('P4 false COUNT_ROWS rejection not established')
                    fixture_process.stdin.write(json.dumps({
                        'command': 'done', 'task_id': ready['task_id']}) + '\n')
                    fixture_process.stdin.flush()
                    verified = line(fixture_process, 30)['verified']
                    fixture_process.wait(timeout=30)
                    if (fixture_process.returncode != 0 or
                            verified['stage'] != 'INDEPENDENT_REJECTED' or
                            verified['publication_attempts'] != 0 or
                            verified['final_receipts'] != 0):
                        raise RuntimeError('P4 false oracle PostgreSQL state invalid')
                    roles.admin('DROP TABLE ' + schema.STAGE + '.' + stage_name + ';',
                                private_sql=True)
                    if (stage_table._grant_rows(stage_name) or
                            _count(schema.RUNTIME + '.batch_ledger') != 0 or
                            _count(schema.CUSTOMER_TARGET + '.region_counts') != 0):
                        raise RuntimeError('P4 false oracle cleanup failed')
                    schema.verify_grants(())
                    clean = True
                    return {'status': 'P4_CUSTOMER_FALSE_ORACLE_REJECTED',
                            'format': fmt, 'run_id': ready['run_id'],
                            'task_id': ready['task_id'], 'staging_rows': 2,
                            'final_rows': 0, 'ledger_rows': 0,
                            'publication_attempts': 0, 'final_receipts': 0,
                            'automatic_replay': False, 'cleanup': 'VERIFIED',
                            'source_backup_id': backup['id'],
                            'minimum_available_gib': round(minimum / 1024**2, 2)}
                expected_final = expected_stage_rows if publish else 0
                expected_ledger = 1 if publish else 0
                if (not result['claimed'] or result['run_id'] != ready['run_id'] or
                        result['publication_attempt'] != (
                            'RESERVED' if publish else 'NOT_RESERVED') or
                        result['independent_verification'] != 'PASS' or
                        (publish and result.get('independent_final_verification') != 'PASS') or
                        result['external_result'] != 'UNKNOWN' or
                        result['automatic_replay'] is not False or
                        result['heartbeat_count'] < 1 or
                        _count(schema.STAGE + '.' + stage_name) != expected_stage_rows or
                        _count(final_table) != expected_final or
                        _count(schema.CUSTOMER_TARGET + '.region_counts' if decimal else
                               schema.DECIMAL_TARGET + '.raw_rows') != 0 or
                        _count(schema.RUNTIME + '.batch_ledger') != expected_ledger or
                        _count(schema.TARGET + '.copied') != 0 or
                        _count(schema.RUNTIME + '.fenced_runs') != 0):
                    raise RuntimeError('P4 customer physical stage oracle failed')
                if publish:
                    if not decimal:
                        rows = roles.admin(
                            "SELECT region||'|'||n_customers||'|'||_etl_row_seq "
                            'FROM ' + final_table + ' '
                            "WHERE _etl_batch_key='" + ready['run_id'] +
                            "' ORDER BY _etl_row_seq;")
                        if rows.splitlines() != ['北區|1|1', '南區|2|2']:
                            raise RuntimeError('P4 customer final value oracle failed')
                    contract = bridge.reservation['contract']
                    password = private.read('runner')
                    try:
                        duplicate = final._java(
                            vnet, final.writer_container_name(ready['task_id']),
                            final._fixed_source('P4DecimalFinalWriter.java' if decimal else
                                                'P4CustomerFinalWriter.java',
                                                final_ledger.DECIMAL_WRITER_DIGEST if decimal else
                                                final_ledger.CUSTOMER_WRITER_DIGEST),
                            [ready['run_id'], contract['scope_key'], stage_name],
                            'runner', password)
                    finally:
                        password = b''
                    if (duplicate != {'status': 'ALREADY_PUBLISHED'} or
                            _count(final_table) != expected_final or
                            _count(schema.RUNTIME + '.batch_ledger') != 1):
                        raise RuntimeError('P4 customer duplicate write was not blocked')
                completion = {'command': 'done', 'task_id': ready['task_id']}
                if publish or zero:
                    completion.update(worker_id=bridge.claimed['worker_id'],
                                      epoch=bridge.claimed['epoch'],
                                      lease_token=bridge.claimed['lease_token'])
                fixture_process.stdin.write(json.dumps(completion) + '\n')
                fixture_process.stdin.flush()
                if publish:
                    request = line(fixture_process, 30)['reconciliation_ready']
                    if request['task_id'] != ready['task_id']:
                        raise RuntimeError('P4 customer reconciliation request changed')
                    forbidden = lambda: (_ for _ in ()).throw(
                        RuntimeError('P0 verifier credential must not be read'))
                    with patch.object(schema, 'expected_stage_tables',
                                      lambda: fixture_stage_tables(
                                          db, 'p4_' + source_kind + '_stage')):
                        proof = reconciliation.observe_committed(
                            bridge, ready['task_id'], vnet, forbidden)
                    fixture_process.stdin.write(json.dumps({
                        'command': 'observed', 'proof_id': proof['proof_id'],
                        'proof_digest': proof['evidence_digest']}) + '\n')
                    fixture_process.stdin.flush()
                    verified = line(fixture_process, 30)['verified']
                else:
                    verified = line(fixture_process, 30)['verified']
                fixture_process.wait(timeout=30)
                if (fixture_process.returncode != 0 or
                        verified['run_id'] != ready['run_id'] or
                        verified['task_id'] != ready['task_id'] or
                        verified['stage'] != 'INDEPENDENT_PASS' or
                        verified['rows'] != expected_stage_rows or
                        verified['publication_attempts'] != expected_ledger or
                        verified['final_receipts'] != expected_ledger or
                        (publish and verified.get('reconciliation') != 'HUMAN_CONFIRMED')):
                    raise RuntimeError('P4 customer PostgreSQL receipt invalid')
                if publish:
                    roles.admin("DELETE FROM " + final_table +
                                " WHERE _etl_batch_key='" +
                                ready['run_id'] + "'; COMMIT;", private_sql=True)
                    roles.admin("DELETE FROM " + schema.RUNTIME +
                                ".batch_ledger WHERE batch_key='" +
                                ready['run_id'] + "'; COMMIT;", private_sql=True)
                roles.admin('DROP TABLE ' + schema.STAGE + '.' + stage_name + ';',
                            private_sql=True)
                if publish:
                    roles.admin('UPDATE ' + schema.RUNTIME + '.write_guard '
                                'SET generation=' + generation +
                                " WHERE scope='" + guard_scope + "'; COMMIT;",
                                private_sql=True)
                if (roles.admin("SELECT COUNT(*) FROM v_catalog.tables "
                     "WHERE table_schema='etl_ai_p4_stage';") != '0' or
                        stage_table._grant_rows(stage_name) or
                        any(_count(name) for name in (
                            schema.RUNTIME + '.batch_ledger',
                            schema.TARGET + '.copied',
                            schema.CUSTOMER_TARGET + '.region_counts',
                            schema.DECIMAL_TARGET + '.raw_rows',
                            schema.RUNTIME + '.fenced_runs'))):
                    raise RuntimeError('P4 customer physical cleanup failed')
                if roles.admin('SELECT generation FROM ' + schema.RUNTIME +
                               ".write_guard WHERE scope='" + guard_scope + "';") != generation:
                    raise RuntimeError('P4 customer guard cleanup failed')
                schema.verify_grants(())
                clean = True
                return {'status': ('P4_DECIMAL_ZERO_STAGE_PASS' if zero else
                                   'P4_DECIMAL_FINAL_PASS' if decimal and publish else
                                   'P4_CUSTOMER_FINAL_PASS' if publish else
                                   'P4_DECIMAL_STAGE_PASS' if decimal else
                                   'P4_CUSTOMER_STAGE_PASS'), 'format': fmt,
                        'run_id': ready['run_id'], 'task_id': ready['task_id'],
                        'grant': 'CONSUMED', 'staging_rows': expected_stage_rows,
                        'verifier': 'INDEPENDENT_PASS',
                        'final_rows': expected_final,
                        'ledger_rows': expected_ledger,
                        'publication_attempts': expected_ledger,
                        'duplicate': 'ALREADY_PUBLISHED' if publish else None,
                        'reconciliation': 'HUMAN_CONFIRMED' if publish else None,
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
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--false-oracle', action='store_true')
    parser.add_argument('--zero', action='store_true')
    parser.add_argument('--profile', choices=('customer', 'decimal'),
                        default='customer')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.manifest, args.format, publish=args.publish,
                             decimal=args.profile == 'decimal',
                             false_oracle=args.false_oracle, zero=args.zero),
                         sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError,
            subprocess.SubprocessError) as error:
        print('P4 customer stage refused: ' + str(error).splitlines()[0][:180],
              file=sys.stderr)
        raise SystemExit(1) from None
