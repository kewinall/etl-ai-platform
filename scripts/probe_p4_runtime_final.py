"""Bounded physical oracle for dedicated P4 final and fenced-absence roles.

This is an isolated prerequisite probe, not an API Run or live dispatch. It
requires a fresh verified offline backup and retains a failed scene for review.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import p4_final_ledger as final
import p4_runtime_final_ledger as runtime_final
import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_secrets as private
import p4_runtime_stage_table as stage
import p4_runtime_staging as staging
from p4_verifier_probe import FLOOR_KIB, LAB, inspect, memory_kib
from p4_vertica_backup import stopped_lab
from p4_vertica_restore_check import source_backup
from probe_p4_runtime_stage_table import example

ROOT = Path(__file__).resolve().parents[1]
START_RESERVE_KIB = 13 * 1024 * 1024 // 2
FENCE_DIGEST = '992a2b12f8258b62722c786352ae2e73646cb68e071c5f9619295d033322046e'
ABSENT_DIGEST = '945560bcc31332e195947da4d7d79c2b965ed5c5ad1349d37f08ec106e082b4c'


def _count(name):
    value = roles.admin('SELECT COUNT(*) FROM ' + name + ';')
    if not value.isdigit():
        raise RuntimeError('P4 runtime row count malformed')
    return int(value)


def _idle_platform():
    query = ("SELECT paused::text||'|'||(SELECT COUNT(*) FROM queue_tasks "
             "WHERE status IN ('RUNNING','UNKNOWN'))::text FROM queue_control;")
    result = subprocess.run(
        ['docker', 'exec', 'etl-ai-trial-db-1', 'psql', '-X', '-q', '-A', '-t',
         '-v', 'ON_ERROR_STOP=1', '-U', 'etl_ai', '-d', 'etl_ai', '-c', query],
        capture_output=True, text=True, timeout=20, check=False)
    if result.returncode or result.stdout.strip() != 'true|0':
        raise RuntimeError('P4 physical probe requires paused idle platform')


def _marker(name, marker):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = subprocess.run(['docker', 'logs', name], capture_output=True,
                                timeout=5, check=False)
        if result.returncode == 0 and marker.encode() in result.stdout:
            return
        time.sleep(0.2)
    raise RuntimeError('P4 physical writer marker unavailable')


def _running(name):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = subprocess.run(['docker', 'inspect', '--format',
                                 '{{.State.Running}}', name], capture_output=True,
                                text=True, timeout=5, check=False)
        if result.returncode == 0 and result.stdout.strip() == 'true':
            return
        time.sleep(0.2)
    raise RuntimeError('P4 physical fencer did not start')


def run(manifest_path):
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 physical probe requires deployment checkout')
    backup, _ = source_backup(manifest_path)
    if (datetime.now(UTC) - datetime.fromisoformat(
            backup['created_at_utc'])).total_seconds() > 7200:
        raise RuntimeError('P4 physical probe requires fresh verified backup')
    stopped_lab()
    _idle_platform()
    if memory_kib() < START_RESERVE_KIB or shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('P4 physical probe resource gate failed')
    for role in private.ROLES:
        private.read(role)
    writer = final._fixed_source('P4RuntimeFinalWriter.java', runtime_final.WRITER_DIGEST)
    verifier = final._fixed_source('P4RuntimeFinalVerifier.java', runtime_final.VERIFIER_DIGEST)
    fencer = final._fixed_source('P4RuntimeRunFence.java', FENCE_DIGEST)
    absent = final._fixed_source('P4RuntimeAbsentVerifier.java', ABSENT_DIGEST)
    committed, committed_envelope, committed_members = example()
    missing, missing_envelope, missing_members = example()
    if committed['run_id'] == missing['run_id']:
        raise RuntimeError('P4 probe Run identities repeated')
    network = 'etl-ai-p4-runtime-final-' + committed['run_id'].replace('-', '')[:12]
    name = 'etl-ai-p4-runtime-probe-' + committed['run_id'].replace('-', '')[:12]
    started = connected = created_network = clean = False
    created_tables = []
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
            raise RuntimeError('P4 physical probe memory floor breached')

    def call(source, args, role, label, *, test_mode=False):
        pulse()
        secret = private.read(role)
        try:
            return final._java(network, name + '-' + label, source, args,
                               role, secret, test_mode=test_mode)
        finally:
            secret = b''

    def insert_stage(scope):
        table = schema.STAGE + '.' + scope['staging_table']
        schema.access('runner', "INSERT INTO " + table +
                      " VALUES ('001',10.25); COMMIT;", allowed=True)
        if _count(table) != 1:
            raise RuntimeError('P4 stage row oracle failed')

    try:
        roles.command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
        roles.command(['docker', 'network', 'create', '--internal', network])
        created_network = True
        roles.command(['docker', 'start', LAB], timeout=90)
        started = True
        roles.command(['docker', 'network', 'connect', '--alias', LAB, network, LAB])
        connected = True
        for _ in range(90):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB + 512 * 1024:
                raise RuntimeError('P4 physical probe startup reserve low')
            if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                break
            time.sleep(1)
        else:
            raise RuntimeError('P4 physical probe lab not healthy')
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            staging._network(network)
            if schema.expected_stage_tables():
                raise RuntimeError('P4 physical probe requires empty stage baseline')
            schema.verify_grants(schema.expected_stage_tables())
            tracked = (schema.RUNTIME + '.batch_ledger',
                       schema.TARGET + '.copied',
                       schema.CUSTOMER_TARGET + '.region_counts',
                       schema.RUNTIME + '.fenced_runs')
            if any(_count(table) for table in tracked):
                raise RuntimeError('P4 runtime tables require empty baseline')
            generation = roles.admin('SELECT generation FROM ' + schema.RUNTIME +
                                     ".write_guard WHERE scope='etl_ai_p4_synthetic.copied';")
            if not generation.isdigit():
                raise RuntimeError('P4 runtime guard generation invalid')
            for scope, envelope, members in (
                    (committed, committed_envelope, committed_members),
                    (missing, missing_envelope, missing_members)):
                stage.provision(scope, envelope, members, pulse)
                created_tables.append(scope['staging_table'])
                insert_stage(scope)
            schema.verify_grants(created_tables)
            run = committed['run_id']
            scope_key = hashlib.sha256(('runtime-committed:' + run).encode()).hexdigest()
            args = [run, scope_key, committed['staging_table']]
            written = call(writer, args, 'runner', 'writer')
            observed = call(verifier, [run, scope_key], 'verifier', 'verify')
            duplicate = call(writer, args, 'runner', 'writer')
            if (written != {'status': 'COMMIT_ACKNOWLEDGED'}
                    or observed != {'status': 'VERIFIED_COMMITTED', 'final_rows': 1,
                                    'ledger_rows': 1, 'read_only': True}
                    or duplicate != {'status': 'ALREADY_PUBLISHED'}):
                raise RuntimeError('P4 physical committed/duplicate oracle failed')
            absent_run, absent_task = missing['run_id'], missing['task_id']
            absent_scope = hashlib.sha256(('runtime-absent:' + absent_run).encode()).hexdigest()
            absence_args = [absent_run, absent_scope, absent_task]
            unfenced = call(absent, absence_args, 'verifier', 'absent')
            if unfenced.get('status') != 'PROGRAM_FAILED':
                raise RuntimeError('P4 unfenced absence was accepted')
            old_name = name + '-old'
            fence_name = name + '-fence'
            with ThreadPoolExecutor(max_workers=2) as pool:
                old = pool.submit(call, writer,
                                  [absent_run, absent_scope, missing['staging_table'],
                                   'HOLD_AFTER_FINAL_30S'], 'runner', 'old',
                                  test_mode=True)
                try:
                    _marker(old_name, 'P4_HOLD_AFTER_FINAL_STARTED')
                    waiting = pool.submit(call, fencer, absence_args,
                                          'fencer', 'fence')
                    _running(fence_name)
                    time.sleep(1.5)
                    if waiting.done():
                        raise RuntimeError('P4 fencer bypassed active writer')
                finally:
                    subprocess.run(['docker', 'stop', '--time', '1', old_name],
                                   capture_output=True, check=False)
                old_result = old.result(timeout=30)
                fence_result = waiting.result(timeout=30)
            fenced = call(absent, absence_args, 'verifier', 'absent')
            retry = call(writer, [absent_run, absent_scope,
                                  missing['staging_table']], 'runner', 'writer')
            repeat_fence = call(fencer, absence_args, 'fencer', 'fence')
            if (old_result.get('status') != 'PROGRAM_FAILED'
                    or fence_result != {'status': 'FENCE_COMMITTED'}
                    or fenced != {'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                                  'ledger_rows': 0, 'fenced': True, 'read_only': True}
                    or retry != {'status': 'FENCED'}
                    or repeat_fence != {'status': 'ALREADY_FENCED'}
                    or tuple(_count(table) for table in tracked) != (1, 1, 1)):
                raise RuntimeError('P4 physical fenced-absence oracle failed')
            pulse()
            roles.admin("DELETE FROM " + schema.TARGET + ".copied WHERE "
                        "_etl_batch_key='" + run + "'; COMMIT;", private_sql=True)
            roles.admin("DELETE FROM " + schema.RUNTIME + ".batch_ledger WHERE "
                        "batch_key='" + run + "'; COMMIT;", private_sql=True)
            roles.admin("DELETE FROM " + schema.RUNTIME + ".fenced_runs WHERE "
                        "run_id='" + absent_run + "'; COMMIT;", private_sql=True)
            for table in created_tables:
                roles.admin('DROP TABLE ' + schema.STAGE + '.' + table + ';', private_sql=True)
            roles.admin('UPDATE ' + schema.RUNTIME + '.write_guard SET generation=' +
                        generation + " WHERE scope='etl_ai_p4_synthetic.copied'; COMMIT;",
                        private_sql=True)
            if (any(_count(table) for table in tracked)
                    or roles.admin('SELECT generation FROM ' + schema.RUNTIME +
                                   ".write_guard WHERE scope='etl_ai_p4_synthetic.copied';")
                    != generation
                    or any(roles.admin("SELECT COUNT(*) FROM v_catalog.tables WHERE "
                                       "table_schema='" + schema.STAGE +
                                       "' AND table_name='" + table + "';") != '0'
                           for table in created_tables)
                    or any(stage._grant_rows(table) for table in created_tables)):
                raise RuntimeError('P4 physical probe cleanup incomplete')
            schema.verify_grants(schema.expected_stage_tables())
            pulse()
            clean = True
            return {'status': 'PHYSICAL_RUNTIME_FINAL_PASS',
                    'committed': 'VERIFIED_COMMITTED',
                    'duplicate': 'ALREADY_PUBLISHED',
                    'unfenced_absence': 'REJECTED',
                    'fenced_absence': 'VERIFIED_ABSENT',
                    'stale_writer_retry': 'FENCED', 'cleanup': 'VERIFIED',
                    'backup_id': backup['id'],
                    'minimum_available_gib': round(minimum / 1024**2, 2),
                    'p0_roles_used': False, 'automatic_replay': False}
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
    finally:
        stop_watch.set()
        if connected:
            subprocess.run(['docker', 'network', 'disconnect', '-f', network, LAB],
                           capture_output=True, check=False)
        if started:
            subprocess.run(['docker', 'stop', '--time', '10', LAB],
                           capture_output=True, check=False)
        if created_network:
            subprocess.run(['docker', 'network', 'rm', network],
                           capture_output=True, check=False)
        restore = subprocess.run(['docker', 'update', '--memory', '8g',
                                  '--memory-swap', '16g', LAB],
                                 capture_output=True, check=False)
        state = inspect()
        if (restore.returncode or state['State']['Running']
                or state['HostConfig']['Memory'] != 8 * 1024**3
                or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
            raise RuntimeError('P4 physical probe lab cleanup failed')
        if not clean:
            print('P4 physical runtime failure scene retained; inspect dedicated '
                  'target, ledger, fence and stage tables before recovery', file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    arguments = parser.parse_args()
    try:
        print(json.dumps(run(arguments.manifest), sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError,
            subprocess.SubprocessError) as error:
        print('P4 physical runtime probe refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
