"""Physical one-shot stage-table/role probe; keeps failures for reconciliation."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_secrets as private
import p4_runtime_stage_table as stage
from p4_verifier_probe import FLOOR_KIB, LAB, inspect, memory_kib
from p4_vertica_backup import stopped_lab
from p4_vertica_restore_check import source_backup

ROOT = Path(__file__).resolve().parents[1]


def example():
    run_id, task_id = str(uuid4()), str(uuid4())
    hpl = b'<pipeline>fixed physical grant probe</pipeline>'
    manifest = {
        'run_id': run_id, 'staging_schema': schema.STAGE,
        'staging_table': 'stg_' + run_id.replace('-', ''),
        'staging_columns': stage.EXPECTED_COLUMNS,
        'target_spec': {'connection_ref': 'aiserver_trial',
                        'schema_name': 'etl_ai_p4_synthetic',
                        'table_name': 'copied', 'mode': 'APPEND',
                        'error_policy': 'REJECT_BATCH',
                        'fields': [{'name': 'id', 'type': 'STRING'},
                                   {'name': 'amount', 'type': 'DECIMAL',
                                    'precision': 18, 'scale': 2}]},
        'staging_only': True, 'final_write_authorized': False,
        'bound_hpl_sha256': hashlib.sha256(hpl).hexdigest(),
    }
    manifest['target_digest'] = hashlib.sha256(json.dumps(
        manifest['target_spec'], sort_keys=True, separators=(',', ':'),
        ensure_ascii=False).encode()).hexdigest()
    manifest['manifest_digest'] = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False).encode()).hexdigest()
    scope = {'run_id': run_id, 'task_id': task_id, 'epoch': 1,
             'staging_schema': schema.STAGE,
             'staging_table': manifest['staging_table'],
             'staging_manifest_digest': manifest['manifest_digest'],
             'bound_hpl_sha256': manifest['bound_hpl_sha256']}
    return scope, {'run_id': run_id, 'task_id': task_id,
                   'epoch': 1, 'manifest': manifest}, {'bound.hpl': hpl}


def run(manifest_path):
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 physical stage probe requires deployment checkout')
    backup, _ = source_backup(manifest_path)
    created = datetime.fromisoformat(backup['created_at_utc'])
    if (datetime.now(UTC) - created).total_seconds() > 7200:
        raise RuntimeError('P4 physical stage probe requires a fresh verified backup')
    stopped_lab()
    if (memory_kib() < 13 * 1024 * 1024 // 2 or
            shutil.disk_usage('/home').free < 20 * 1024**3):
        raise RuntimeError('P4 physical stage probe resource gate failed')
    for role in private.ROLES:
        private.read(role)
    scope, envelope, members = example()
    table = scope['staging_table']
    started = clean = False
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
            raise RuntimeError('P4 physical stage probe resource floor breached')

    try:
        roles.command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
        roles.command(['docker', 'start', LAB], timeout=90)
        started = True
        for _ in range(90):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB + 512 * 1024:
                raise RuntimeError('P4 physical stage probe startup floor breached')
            if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                break
            time.sleep(1)
        else:
            raise RuntimeError('P4 physical stage probe lab not healthy')
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            result = stage.provision(scope, envelope, members, pulse)
            if result['privilege_checks'] != 6 or violation.is_set():
                raise RuntimeError('P4 physical stage privilege probe failed')
            roles.admin('DROP TABLE ' + schema.STAGE + '.' + table + ';', private_sql=True)
            if roles.admin("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema='" +
                           schema.STAGE + "' AND table_name='" + table + "';") != '0':
                raise RuntimeError('P4 physical stage cleanup incomplete')
            if stage._grant_rows(table):
                raise RuntimeError('P4 physical stage grant cleanup incomplete')
            clean = True
            return {'status': 'PHYSICAL_STAGE_ROLE_PROBE_PASS',
                    'privilege_checks': result['privilege_checks'],
                    'staging_table': table,
                    'minimum_available_gib': round(minimum / 1024**2, 2),
                    'backup_id': backup['id'], 'cleanup': 'VERIFIED',
                    'p0_roles_used': False}
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
    finally:
        stop_watch.set()
        if started:
            subprocess.run(['docker', 'stop', '--time', '10', LAB],
                           capture_output=True, check=False)
        restore = subprocess.run(['docker', 'update', '--memory', '8g',
                                  '--memory-swap', '16g', LAB],
                                 capture_output=True, check=False)
        final = inspect()
        if (restore.returncode or final['State']['Running'] or
                final['HostConfig']['Memory'] != 8 * 1024**3 or
                final['HostConfig']['MemorySwap'] != 16 * 1024**3):
            raise RuntimeError('P4 physical stage probe lab cleanup failed')
        if not clean:
            print('P4 physical stage failure scene retained: ' + schema.STAGE +
                  '.' + table, file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.manifest), sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError,
            subprocess.SubprocessError) as error:
        print('P4 physical stage probe refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
