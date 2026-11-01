"""Boot an offline Vertica backup in a disposable, isolated Docker volume."""
import argparse
import json
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from pathlib import Path

from p4_verifier_probe import FLOOR_KIB, memory_kib
from p4_vertica_backup import (
    BACKUPS,
    LAB_ID,
    LAB_IMAGE,
    SOURCES,
    digest,
    private_directory,
    private_file,
    stopped_lab,
    validate_archive,
)

ROOT = Path(__file__).resolve().parents[1]
LOADER_IMAGE = ('python:3.12-slim@sha256:'
                'aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159')
SECRET_SOURCE = '/srv/secrets/vertica/password'
LABEL_LEVEL = 's0:c375,c904'
P0_TABLES = ('batch_ledger', 'target_customer_counts', 'target_rows', 'target_groups')
P4_TABLES = ('etl_ai_p4_runtime.write_guard', 'etl_ai_p4_runtime.batch_ledger',
             'etl_ai_p4_runtime.fenced_runs', 'etl_ai_p4_synthetic.copied')
EXPECTED = (9, 7, 10, 6, 1, 0, 0, 0)
CUSTOMER_TABLE = 'etl_ai_p4_customer.region_counts'
CUSTOMER_EXPECTED = (9, 7, 10, 6, 2, 0, 0, 0, 0)
DECIMAL_TABLE = 'etl_ai_p4_decimal.raw_rows'
DECIMAL_EXPECTED = (9, 7, 10, 6, 3, 0, 0, 0, 0, 0)
QUERY_CODE = '''import os,subprocess,sys
from pathlib import Path
os.environ['VSQL_PASSWORD']=Path('/run/secrets/vertica_password').read_text().strip()
sql=sys.stdin.read()
r=subprocess.run(['/opt/vertica/bin/vsql','-X','-h','127.0.0.1','-p','5433',
    '-U','dbadmin','-d','AIServer','-v','ON_ERROR_STOP=1','-A','-t'],
    input=sql,universal_newlines=True,
    stdout=subprocess.PIPE,stderr=subprocess.PIPE)
sys.stdout.write(r.stdout if r.returncode==0 else 'QUERY_FAILED')
sys.exit(r.returncode)
'''


def command(args, *, timeout=120, input_file=None):
    result = subprocess.run(args, stdin=input_file, capture_output=True,
                            timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError('P4 restore Docker operation failed: ' + args[1])
    return result.stdout.decode().strip()


def source_backup(manifest_path):
    manifest_path = Path(manifest_path)
    if (manifest_path.name != 'manifest.json' or manifest_path.is_symlink()
            or manifest_path.parent.parent != BACKUPS):
        raise RuntimeError('P4 restore manifest path invalid')
    private_directory(ROOT / '.state')
    private_directory(BACKUPS)
    private_directory(manifest_path.parent)
    private_file(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    if (not isinstance(manifest, dict)
            or manifest.get('state') != 'OFFLINE_ARCHIVE_EXTRACT_VERIFIED'
            or manifest.get('id') != manifest_path.parent.name
            or manifest.get('container_id') != LAB_ID
            or manifest.get('image_id') != LAB_IMAGE
            or manifest.get('raw_p0_role_secret_directory') != 'EXCLUDED'
            or not isinstance(manifest.get('archives'), dict)
            or set(manifest['archives']) != set(SOURCES)):
        raise RuntimeError('P4 restore manifest contract mismatch')
    archives = {}
    for source in SOURCES:
        row = manifest['archives'][source]
        if not isinstance(row, dict) or row.get('file') != source + '.tar':
            raise RuntimeError('P4 restore archive name invalid')
        archive = manifest_path.parent / row['file']
        try:
            files = validate_archive(archive, source)
        except tarfile.TarError as error:
            raise RuntimeError('P4 restore archive format invalid') from error
        if (digest(archive) != row.get('sha256') or
                archive.stat().st_size != row.get('bytes') or
                len(files) != row.get('files')):
            raise RuntimeError('P4 restore archive digest mismatch')
        archives[source] = archive
    return manifest, archives


def original_contract():
    state = stopped_lab()
    if (state['Config']['Hostname'] != '4d2487fbdc31'
            or state['Config']['User'] != '20000:20000'
            or state['HostConfig']['ShmSize'] != 2 * 1024**3
            or state['HostConfig']['Ulimits'] != [
                {'Name': 'nofile', 'Soft': 65536, 'Hard': 65536}]
            or state['ProcessLabel'] != 'system_u:system_r:container_t:' + LABEL_LEVEL):
        raise RuntimeError('P4 original lab runtime contract changed')
    mounts = {item['Destination']: item for item in state['Mounts']}
    if (mounts['/data']['Source'] != '/srv/docker/vertica/data'
            or mounts['/run/secrets/vertica_password']['Source'] != SECRET_SOURCE
            or mounts['/run/secrets/vertica_password']['RW']):
        raise RuntimeError('P4 original lab mount contract changed')
    return state


def load_volume(volume, archives):
    for source in SOURCES:
        with archives[source].open('rb') as stream:
            command(['docker', 'run', '--rm', '-i', '--pull=never',
                     '--network', 'none', '--user', '0:0', '--read-only',
                     '--memory', '512m', '--memory-swap', '512m',
                     '--pids-limit', '128', '--cap-drop', 'ALL',
                     '--cap-add', 'CHOWN', '--cap-add', 'FOWNER',
                     '--security-opt', 'no-new-privileges',
                     '--mount', f'type=volume,source={volume},target=/data',
                     '--entrypoint', 'tar', LOADER_IMAGE,
                     '-xpf', '-', '-C', '/data'], input_file=stream, timeout=900)


def clone_contract(name, volume):
    state = json.loads(command(['docker', 'inspect', name]))[0]
    mounts = {item['Destination']: item for item in state['Mounts']}
    if (state['Image'] != LAB_IMAGE or state['HostConfig']['NetworkMode'] != 'none'
            or state['HostConfig']['PortBindings']
            or state['HostConfig']['Memory'] != 6 * 1024**3
            or state['HostConfig']['MemorySwap'] != 6 * 1024**3
            or state['HostConfig']['Ulimits'] != [
                {'Name': 'nofile', 'Soft': 65536, 'Hard': 65536}]
            or state['Config']['Hostname'] != '4d2487fbdc31'
            or state['Config']['User'] != '20000:20000'
            or set(mounts) != {'/data', '/run/secrets/vertica_password'}
            or mounts['/data']['Name'] != volume
            or mounts['/run/secrets/vertica_password']['Source'] != SECRET_SOURCE
            or mounts['/run/secrets/vertica_password']['RW']):
        raise RuntimeError('P4 restore clone isolation contract failed')
    return state


def query(name, sql, *, timeout=45):
    result = subprocess.run(['docker', 'exec', '-i', name, 'python3', '-c', QUERY_CODE],
                            input=sql.encode(), capture_output=True, timeout=timeout,
                            check=False)
    if result.returncode or not result.stdout:
        raise RuntimeError('P4 restore baseline query failed; output withheld')
    return result.stdout.decode().strip()


def baseline_tables(name):
    rows = query(name, "SELECT table_schema||'.'||table_name FROM v_catalog.tables "
                 "WHERE table_schema IN ('etl_ai_p4_runtime','etl_ai_p4_synthetic',"
                 "'etl_ai_p4_customer','etl_ai_p4_decimal','etl_ai_p4_stage') ORDER BY 1;")
    actual = set(rows.splitlines()) if rows else set()
    legacy = set(P4_TABLES)
    if actual == legacy:
        return P4_TABLES, EXPECTED
    if actual == legacy | {CUSTOMER_TABLE}:
        return P4_TABLES + (CUSTOMER_TABLE,), CUSTOMER_EXPECTED
    if actual == legacy | {CUSTOMER_TABLE, DECIMAL_TABLE}:
        return P4_TABLES + (CUSTOMER_TABLE, DECIMAL_TABLE), DECIMAL_EXPECTED
    raise RuntimeError('P4 restore table baseline mismatch')


def counts(name, tables):
    names = ['etl_ai_p0_20261028.' + table for table in P0_TABLES]
    names += list(tables)
    sql = 'SELECT ' + ','.join('(SELECT COUNT(*) FROM ' + table + ')' for table in names) + ';'
    fields = tuple(query(name, sql).split('|'))
    if len(fields) != len(names) or any(not field.strip().isdigit() for field in fields):
        raise RuntimeError('P4 restore baseline query malformed')
    return tuple(int(field.strip()) for field in fields)


def run(manifest_path):
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 restore check requires deployment checkout')
    original_contract()
    manifest, archives = source_backup(manifest_path)
    if memory_kib() < 13 * 1024 * 1024 // 2 or shutil.disk_usage('/home').free < 30 * 1024**3:
        raise RuntimeError('P4 restore resource preflight failed')
    suffix = uuid.uuid4().hex[:12]
    volume = 'etl-ai-p4-restore-' + suffix
    clone = volume + '-db'
    created_volume = False
    created_clone = False
    success = False
    stop_watch = threading.Event()
    violation = threading.Event()
    minimum = memory_kib()

    def watch():
        nonlocal minimum
        while not stop_watch.wait(1):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB:
                violation.set()
                subprocess.run(['docker', 'stop', '--time', '1', clone],
                               capture_output=True, check=False)
                return

    try:
        command(['docker', 'volume', 'create', volume])
        created_volume = True
        load_volume(volume, archives)
        original_contract()
        command(['docker', 'create', '--name', clone, '--hostname', '4d2487fbdc31',
                 '--network', 'none', '--user', '20000:20000',
                 '--memory', '6g', '--memory-swap', '6g', '--shm-size', '2g',
                 '--ulimit', 'nofile=65536:65536',
                 '--security-opt', 'no-new-privileges',
                 '--security-opt', 'label=level:' + LABEL_LEVEL,
                 '--mount', f'type=volume,source={volume},target=/data',
                 '--mount', f'type=bind,source={SECRET_SOURCE},target=/run/secrets/vertica_password,readonly',
                 LAB_IMAGE])
        created_clone = True
        clone_contract(clone, volume)
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            command(['docker', 'start', clone])
            ready = False
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                state = clone_contract(clone, volume)
                if violation.is_set() or not state['State']['Running']:
                    raise RuntimeError('P4 restore clone stopped before readiness')
                try:
                    if query(clone, 'SELECT 1;', timeout=5) == '1':
                        ready = True
                        break
                except (RuntimeError, subprocess.TimeoutExpired):
                    pass
                time.sleep(1)
            if not ready:
                raise RuntimeError('P4 restore clone SQL readiness timed out')
            tables, expected = baseline_tables(clone)
            actual = counts(clone, tables)
            if actual != expected:
                raise RuntimeError('P4 restore database baseline mismatch')
            if violation.is_set() or shutil.disk_usage('/home').free < 20 * 1024**3:
                raise RuntimeError('P4 restore resource floor breached')
            success = True
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
        return {'status': 'ISOLATED_DATABASE_BOOT_VERIFIED',
                'manifest_sha256': digest(Path(manifest_path)),
                'source_backup_id': manifest['id'], 'counts': actual,
                'minimum_available_gib': round(minimum / 1024**2, 2),
                'network': 'none', 'published_ports': 0,
                'original_lab': 'stopped', 'raw_p0_role_secrets_copied': False}
    finally:
        stop_watch.set()
        if created_clone:
            subprocess.run(['docker', 'stop', '--time', '10', clone],
                           capture_output=True, check=False)
            if success:
                command(['docker', 'rm', clone])
        if success and created_volume:
            command(['docker', 'volume', 'rm', volume])
        if success:
            original_contract()
        else:
            print('P4 restore failure scene retained: ' + clone + ' / ' + volume,
                  file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.manifest), sort_keys=True))
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('P4 isolated Vertica restore refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
