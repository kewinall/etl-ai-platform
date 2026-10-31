"""Install fixed P4 trial tables and verify exact dedicated-user grants.

The persistent runtime namespaces never overlap disposable P0/P4 test tables.
No live dispatch is enabled. This must run from the canonical deployment checkout.
"""
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import p4_runtime_roles as roles
import p4_runtime_secrets as private
from p4_verifier_probe import FLOOR_KIB, LAB, inspect, memory_kib

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = 'etl_ai_p4_runtime'
TARGET = 'etl_ai_p4_synthetic'
STAGE = 'etl_ai_p4_stage'
SCHEMAS = (RUNTIME, TARGET, STAGE)
LAB_ID = '4d2487fbdc31a3087de1bc94c5f9acc34b10bd00e6c0de69891c84878ff19e85'
LAB_IMAGE = 'sha256:333cfd060b480e17d3ed0b4b2aa481b59a88cd7587fe8ac6a7947ab64ff18c83'
TABLE_DDL = {
    (RUNTIME, 'write_guard'): '''CREATE TABLE etl_ai_p4_runtime.write_guard (
        scope VARCHAR(200) NOT NULL PRIMARY KEY ENABLED,
        generation INT NOT NULL);''',
    (RUNTIME, 'batch_ledger'): '''CREATE TABLE etl_ai_p4_runtime.batch_ledger (
        batch_key VARCHAR(100) NOT NULL PRIMARY KEY ENABLED,
        scope_key VARCHAR(64) NOT NULL UNIQUE ENABLED,
        run_id VARCHAR(100) NOT NULL,
        row_count INT NOT NULL);''',
    (RUNTIME, 'fenced_runs'): '''CREATE TABLE etl_ai_p4_runtime.fenced_runs (
        run_id VARCHAR(100) NOT NULL PRIMARY KEY ENABLED,
        scope_key VARCHAR(64) NOT NULL,
        task_id VARCHAR(100) NOT NULL);''',
    (TARGET, 'copied'): '''CREATE TABLE etl_ai_p4_synthetic.copied (
        id VARCHAR(4000), amount NUMERIC(18,2),
        _etl_batch_key VARCHAR(100) NOT NULL,
        _etl_run_id VARCHAR(100) NOT NULL,
        _etl_row_seq INT NOT NULL,
        PRIMARY KEY (_etl_batch_key,_etl_row_seq) ENABLED);''',
}
EXPECTED_COLUMNS = {
    (RUNTIME, 'write_guard'): (
        ('scope', 'varchar(200)', 'f'), ('generation', 'int', 'f')),
    (RUNTIME, 'batch_ledger'): (
        ('batch_key', 'varchar(100)', 'f'), ('scope_key', 'varchar(64)', 'f'),
        ('run_id', 'varchar(100)', 'f'), ('row_count', 'int', 'f')),
    (RUNTIME, 'fenced_runs'): (
        ('run_id', 'varchar(100)', 'f'), ('scope_key', 'varchar(64)', 'f'),
        ('task_id', 'varchar(100)', 'f')),
    (TARGET, 'copied'): (
        ('id', 'varchar(4000)', 't'), ('amount', 'numeric(18,2)', 't'),
        ('_etl_batch_key', 'varchar(100)', 'f'),
        ('_etl_run_id', 'varchar(100)', 'f'), ('_etl_row_seq', 'int', 'f')),
}
PRIVILEGES = {
    ('runner', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('runner', 'SCHEMA', '', TARGET): {'USAGE'},
    ('runner', 'SCHEMA', '', STAGE): {'USAGE'},
    ('verifier', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('verifier', 'SCHEMA', '', TARGET): {'USAGE'},
    ('verifier', 'SCHEMA', '', STAGE): {'USAGE'},
    ('fencer', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('runner', 'TABLE', RUNTIME, 'write_guard'): {'SELECT', 'UPDATE'},
    ('runner', 'TABLE', RUNTIME, 'batch_ledger'): {'SELECT', 'INSERT'},
    ('runner', 'TABLE', RUNTIME, 'fenced_runs'): {'SELECT'},
    ('runner', 'TABLE', TARGET, 'copied'): {'SELECT', 'INSERT'},
    ('verifier', 'TABLE', RUNTIME, 'batch_ledger'): {'SELECT'},
    ('verifier', 'TABLE', RUNTIME, 'fenced_runs'): {'SELECT'},
    ('verifier', 'TABLE', TARGET, 'copied'): {'SELECT'},
    ('fencer', 'TABLE', RUNTIME, 'write_guard'): {'SELECT', 'UPDATE'},
    ('fencer', 'TABLE', RUNTIME, 'fenced_runs'): {'SELECT', 'INSERT'},
}
USER_CODE = '''import os,subprocess,sys
password=sys.stdin.readline().rstrip('\\n')
sql=sys.stdin.read()
os.environ['VSQL_PASSWORD']=password
result=subprocess.run(['/opt/vertica/bin/vsql','-X','-h','127.0.0.1','-p','5433',
    '-U',sys.argv[1],'-d','AIServer','-v','ON_ERROR_STOP=1','-A','-t'],
    input=sql,universal_newlines=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
sys.stdout.write('ALLOWED' if result.returncode == 0 else 'DENIED')
'''


def count(sql):
    value = roles.admin(sql)
    if not value.isdigit():
        raise RuntimeError('P4 catalog count malformed')
    return int(value)


def catalog_tables():
    result = roles.admin("SELECT table_schema||'.'||table_name FROM v_catalog.tables "
                         "WHERE table_schema IN ('etl_ai_p4_runtime','etl_ai_p4_synthetic',"
                         "'etl_ai_p4_stage') "
                         "ORDER BY 1;")
    return set(result.splitlines()) if result else set()


def ensure_tables():
    for schema in SCHEMAS:
        if count("SELECT COUNT(*) FROM v_catalog.schemata WHERE schema_name='" +
                 schema + "';") == 0:
            roles.admin('CREATE SCHEMA ' + schema + ';', private_sql=True)
        if count("SELECT COUNT(*) FROM v_catalog.schemata WHERE schema_name='" +
                 schema + "' AND schema_owner='dbadmin';") != 1:
            raise RuntimeError('P4 runtime schema owner mismatch')
    actual = catalog_tables()
    expected = {schema + '.' + name for schema, name in TABLE_DDL}
    if actual - expected:
        raise RuntimeError('unexpected object in P4 runtime schemas')
    for (schema, name), statement in TABLE_DDL.items():
        if schema + '.' + name not in actual:
            roles.admin(statement, private_sql=True)
    if catalog_tables() != expected:
        raise RuntimeError('P4 runtime table set mismatch')
    if count("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema IN "
             "('etl_ai_p4_runtime','etl_ai_p4_synthetic') "
             "AND owner_name='dbadmin';") != len(TABLE_DDL):
        raise RuntimeError('P4 runtime table owner mismatch')
    for (schema, table), columns in EXPECTED_COLUMNS.items():
        value = roles.admin("SELECT column_name||'|'||LOWER(data_type)||'|'||is_nullable "
                            "FROM v_catalog.columns WHERE table_schema='" + schema +
                            "' AND table_name='" + table +
                            "' ORDER BY ordinal_position;")
        actual_columns = tuple(tuple(line.split('|')) for line in value.splitlines())
        if actual_columns != columns:
            raise RuntimeError('P4 runtime column contract mismatch')
    if count("SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard "
             "WHERE scope='etl_ai_p4_synthetic.copied';") == 0:
        if count('SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard;'):
            raise RuntimeError('P4 runtime guard scope mismatch')
        roles.admin("INSERT INTO etl_ai_p4_runtime.write_guard VALUES "
                    "('etl_ai_p4_synthetic.copied',0); COMMIT;", private_sql=True)
    if count('SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard;') != 1:
        raise RuntimeError('P4 runtime guard count mismatch')
    for schema, table in TABLE_DDL:
        if (schema, table) != (RUNTIME, 'write_guard') and count(
                'SELECT COUNT(*) FROM ' + schema + '.' + table + ';') != 0:
            raise RuntimeError('P4 runtime target already contains data')


def catalog_grants():
    query = ("SELECT grantee||'|'||object_type||'|'||COALESCE(object_schema,'')||'|'||"
             "object_name||'|'||privileges_description FROM v_catalog.grants "
             "WHERE grantee IN ('etl_ai_trial_runner','etl_ai_trial_verifier',"
             "'etl_ai_trial_fencer') ORDER BY 1;")
    rows = roles.admin(query)
    actual = {}
    for row in rows.splitlines():
        fields = row.split('|')
        if len(fields) != 5:
            raise RuntimeError('P4 grant catalog malformed')
        grantee, kind, schema, name, detail = fields
        key = (grantee, kind, schema, name)
        if key in actual or '*' in detail:
            raise RuntimeError('duplicate or delegable P4 grant')
        actual[key] = {part.strip() for part in detail.split(',')}
    return actual


def expected_grants():
    expected = {(private.ROLES[role], kind, schema, name): value
                for (role, kind, schema, name), value in PRIVILEGES.items()}
    for username in private.ROLES.values():
        expected[(username, 'RESOURCEPOOL', '', 'general')] = {'USAGE'}
    return expected


def ensure_grants():
    expected = expected_grants()
    for key, rights in catalog_grants().items():
        if key not in expected or not rights <= expected[key]:
            raise RuntimeError('unexpected preexisting P4 dedicated user grant')
    for (role, object_type, schema, name), privileges in PRIVILEGES.items():
        user = private.ROLES[role]
        target = 'SCHEMA ' + name if object_type == 'SCHEMA' else 'TABLE ' + schema + '.' + name
        roles.admin('GRANT ' + ','.join(sorted(privileges)) + ' ON ' + target +
                    ' TO ' + user + ';', private_sql=True)


def verify_grants():
    if catalog_grants() != expected_grants():
        raise RuntimeError('P4 dedicated user grant matrix mismatch')
    if count("SELECT COUNT(*) FROM v_catalog.grants WHERE object_type='SCHEMA' "
             "AND object_name='etl_ai_p4_stage' AND grantee NOT IN "
             "('dbadmin','etl_ai_trial_runner','etl_ai_trial_verifier');"):
        raise RuntimeError('P4 staging schema has unexpected grantee')


def access(role, sql, *, allowed):
    username = private.ROLES[role]
    password = private.read(role)
    result = subprocess.run(['docker', 'exec', '-i', LAB, 'python3', '-c', USER_CODE,
                             username], input=password + b'\n' + sql.encode(),
                            capture_output=True, timeout=40, check=False)
    expected = b'ALLOWED' if allowed else b'DENIED'
    if result.returncode or result.stdout != expected:
        raise RuntimeError('P4 role privilege probe failed for ' + role)


def verify_access():
    guard_update = ("UPDATE etl_ai_p4_runtime.write_guard SET generation=generation+1 "
                    "WHERE scope='etl_ai_p4_synthetic.copied'; ROLLBACK;")
    target_insert = ("INSERT INTO etl_ai_p4_synthetic.copied VALUES "
                     "('001',10.25,'probe','probe',1); ROLLBACK;")
    fence_insert = ("INSERT INTO etl_ai_p4_runtime.fenced_runs VALUES "
                    "('probe','probe','probe'); ROLLBACK;")
    checks = [
        ('runner', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', True),
        ('runner', guard_update, True),
        ('runner', target_insert, True),
        ('runner', fence_insert, False),
        ('runner', 'UPDATE etl_ai_p4_runtime.batch_ledger SET row_count=0;', False),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.fenced_runs;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_synthetic.copied;', True),
        ('verifier', target_insert, False),
        ('verifier', 'UPDATE etl_ai_p4_runtime.write_guard SET generation=1;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.fenced_runs;', True),
        ('fencer', guard_update, True),
        ('fencer', fence_insert, True),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_synthetic.copied;', False),
    ]
    for role in private.ROLES:
        checks.append((role,
                       'SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1;',
                       False))
    for role, sql, allowed in checks:
        access(role, sql, allowed=allowed)
    if count('SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard;') != 1:
        raise RuntimeError('P4 guard row changed by access probe')
    for schema, table in TABLE_DDL:
        if (schema, table) != (RUNTIME, 'write_guard') and count(
                'SELECT COUNT(*) FROM ' + schema + '.' + table + ';') != 0:
            raise RuntimeError('P4 privilege probe left data')
    return len(checks)


def run():
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 schema operation requires deployment checkout')
    state = inspect()
    if (state['Id'] != LAB_ID or state['Image'] != LAB_IMAGE
            or state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('P4 lab must be stopped at original limits')
    if (memory_kib() < 13 * 1024 * 1024 // 2 or
            shutil.disk_usage('/home').free < 20 * 1024**3):
        raise RuntimeError('P4 schema host resource gate failed')
    private.provision_once()
    lab_started = False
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

    try:
        roles.command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
        roles.command(['docker', 'start', LAB], timeout=90)
        lab_started = True
        for _ in range(90):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB + 512 * 1024:
                raise RuntimeError('P4 schema startup reserve breached')
            if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                break
            time.sleep(1)
        else:
            raise RuntimeError('P4 schema lab not healthy')
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            if not all(roles.role_exists(username) for username in private.ROLES.values()):
                raise RuntimeError('P4 dedicated role missing')
            ensure_tables()
            ensure_grants()
            verify_grants()
            checked = verify_access()
            if violation.is_set():
                raise RuntimeError('P4 schema memory floor breached')
            return {'status': 'PASS', 'schema': list(SCHEMAS),
                    'tables': sorted(schema + '.' + name for schema, name in TABLE_DDL),
                    'privilege_checks': checked,
                    'minimum_available_gib': round(minimum / 1024**2, 2)}
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
    finally:
        stop_watch.set()
        if lab_started:
            subprocess.run(['docker', 'stop', '--time', '10', LAB],
                           capture_output=True, check=False)
        restore = subprocess.run(['docker', 'update', '--memory', '8g',
                                  '--memory-swap', '16g', LAB],
                                 capture_output=True, check=False)
        final = inspect()
        if (restore.returncode or final['State']['Running']
                or final['HostConfig']['Memory'] != 8 * 1024**3
                or final['HostConfig']['MemorySwap'] != 16 * 1024**3):
            raise RuntimeError('P4 schema lab cleanup verification failed')


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print('P4 schema provisioning refused: ' + str(error), file=__import__('sys').stderr)
        raise SystemExit(1) from None
