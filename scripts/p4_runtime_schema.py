"""Install fixed P4 trial tables and verify exact dedicated-user grants.

The persistent runtime namespaces never overlap disposable P0/P4 test tables.
No live dispatch is enabled. This must run from the canonical deployment checkout.
"""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

import p4_runtime_roles as roles
import p4_runtime_secrets as private
from p4_runtime_customer_profile import COLUMNS, DECIMAL, DECIMAL_ZERO, profile
from p4_verifier_probe import FLOOR_KIB, LAB, inspect, memory_kib

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = 'etl_ai_p4_runtime'
TARGET = 'etl_ai_p4_synthetic'
CUSTOMER_TARGET = 'etl_ai_p4_customer'
DECIMAL_TARGET = 'etl_ai_p4_decimal'
STAGE = 'etl_ai_p4_stage'
SCHEMAS = (RUNTIME, TARGET, CUSTOMER_TARGET, DECIMAL_TARGET, STAGE)
LAB_ID = '4d2487fbdc31a3087de1bc94c5f9acc34b10bd00e6c0de69891c84878ff19e85'
LAB_IMAGE = 'sha256:333cfd060b480e17d3ed0b4b2aa481b59a88cd7587fe8ac6a7947ab64ff18c83'
PRIVILEGE_PROBE_DIGEST = 'd593d4594adc0dd777735177e18bc3f5b6ec8d4bb844bac0948b5753f0027891'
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
    (CUSTOMER_TARGET, 'region_counts'): '''CREATE TABLE etl_ai_p4_customer.region_counts (
        region VARCHAR(4000) NOT NULL, n_customers INT NOT NULL,
        _etl_batch_key VARCHAR(100) NOT NULL,
        _etl_run_id VARCHAR(100) NOT NULL,
        _etl_row_seq INT NOT NULL,
        PRIMARY KEY (_etl_batch_key,_etl_row_seq) ENABLED);''',
    (DECIMAL_TARGET, 'raw_rows'): '''CREATE TABLE etl_ai_p4_decimal.raw_rows (
        row_id VARCHAR(4000) NOT NULL, group_id VARCHAR(4000),
        amount NUMERIC(18,2), quantity INT NOT NULL,
        _etl_batch_key VARCHAR(100) NOT NULL,
        _etl_run_id VARCHAR(100) NOT NULL,
        _etl_row_seq INT NOT NULL,
        PRIMARY KEY (_etl_batch_key,_etl_row_seq) ENABLED);''',
}
STAGE_COLUMNS = (
    ('c0001', 'varchar(4000)', 't'),
    ('c0002', 'numeric(18,2)', 't'),
)
DECIMAL_STAGE_COLUMNS = (
    ('c0001', 'varchar(4000)', 't'),
    ('c0002', 'varchar(4000)', 't'),
    ('c0003', 'numeric(18,2)', 't'),
    ('c0004', 'int', 't'),
)
STAGE_BINDINGS = [
    {'position': 1, 'stream_name': 'id', 'staging_column': 'c0001'},
    {'position': 2, 'stream_name': 'amount', 'staging_column': 'c0002'},
]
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
    (CUSTOMER_TARGET, 'region_counts'): (
        ('region', 'varchar(4000)', 'f'), ('n_customers', 'int', 'f'),
        ('_etl_batch_key', 'varchar(100)', 'f'),
        ('_etl_run_id', 'varchar(100)', 'f'), ('_etl_row_seq', 'int', 'f')),
    (DECIMAL_TARGET, 'raw_rows'): (
        ('row_id', 'varchar(4000)', 'f'), ('group_id', 'varchar(4000)', 't'),
        ('amount', 'numeric(18,2)', 't'), ('quantity', 'int', 'f'),
        ('_etl_batch_key', 'varchar(100)', 'f'),
        ('_etl_run_id', 'varchar(100)', 'f'), ('_etl_row_seq', 'int', 'f')),
}
PRIVILEGES = {
    ('runner', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('runner', 'SCHEMA', '', TARGET): {'USAGE'},
    ('runner', 'SCHEMA', '', CUSTOMER_TARGET): {'USAGE'},
    ('runner', 'SCHEMA', '', DECIMAL_TARGET): {'USAGE'},
    ('runner', 'SCHEMA', '', STAGE): {'USAGE'},
    ('verifier', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('verifier', 'SCHEMA', '', TARGET): {'USAGE'},
    ('verifier', 'SCHEMA', '', CUSTOMER_TARGET): {'USAGE'},
    ('verifier', 'SCHEMA', '', DECIMAL_TARGET): {'USAGE'},
    ('verifier', 'SCHEMA', '', STAGE): {'USAGE'},
    ('fencer', 'SCHEMA', '', RUNTIME): {'USAGE'},
    ('runner', 'TABLE', RUNTIME, 'write_guard'): {'SELECT', 'UPDATE'},
    ('runner', 'TABLE', RUNTIME, 'batch_ledger'): {'SELECT', 'INSERT'},
    ('runner', 'TABLE', RUNTIME, 'fenced_runs'): {'SELECT'},
    ('runner', 'TABLE', TARGET, 'copied'): {'SELECT', 'INSERT'},
    ('runner', 'TABLE', CUSTOMER_TARGET, 'region_counts'): {'SELECT', 'INSERT'},
    ('runner', 'TABLE', DECIMAL_TARGET, 'raw_rows'): {'SELECT', 'INSERT'},
    ('verifier', 'TABLE', RUNTIME, 'batch_ledger'): {'SELECT'},
    ('verifier', 'TABLE', RUNTIME, 'fenced_runs'): {'SELECT'},
    ('verifier', 'TABLE', TARGET, 'copied'): {'SELECT'},
    ('verifier', 'TABLE', CUSTOMER_TARGET, 'region_counts'): {'SELECT'},
    ('verifier', 'TABLE', DECIMAL_TARGET, 'raw_rows'): {'SELECT'},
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
                         "'etl_ai_p4_customer','etl_ai_p4_decimal','etl_ai_p4_stage') "
                         "ORDER BY 1;")
    return set(result.splitlines()) if result else set()


STAGE_CATALOG_QUERY = '''SELECT COALESCE(json_agg(json_build_object(
        'run_id',a.run_id,'manifest',a.staging_manifest,
        'manifest_digest',a.staging_manifest_digest,
        'plan_schema',p.snapshot->>'staging_schema')),'[]'::json)
        FROM execution_staging_attempts a
        JOIN execution_publication_plans p ON p.intent_id=a.intent_id
            AND p.project_id=a.project_id AND p.run_id=a.run_id
        WHERE a.staging_manifest->>'staging_schema'='etl_ai_p4_stage'
           OR p.snapshot->>'staging_schema'='etl_ai_p4_stage';'''


def stage_tables_from_rows(rows, *, profiles=False):
    """Validate committed PostgreSQL rows before trusting any physical table."""
    if not isinstance(rows, list):
        raise TypeError('P4 stage audit catalog invalid')
    allowed = {}
    for row in rows:
        try:
            manifest = row['manifest']
            run_id = row['run_id']
            table = 'stg_' + re.fullmatch(
                r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
                run_id).group().replace('-', '')
            digest = hashlib.sha256(json.dumps(
                {key: value for key, value in manifest.items()
                 if key != 'manifest_digest'}, sort_keys=True,
                separators=(',', ':'), ensure_ascii=False,
                allow_nan=False).encode()).hexdigest()
            selected = profile(manifest)
            if (row['plan_schema'] != STAGE or
                    manifest['run_id'] != run_id or
                    manifest['staging_schema'] != STAGE or
                    manifest['staging_table'] != table or
                    manifest['staging_columns'] != COLUMNS[selected] or
                    manifest['staging_only'] is not True or
                    manifest['final_write_authorized'] is not False or
                    manifest['manifest_digest'] != row['manifest_digest'] or
                    digest != row['manifest_digest'] or table in allowed):
                raise ValueError('stage binding mismatch')
        except (KeyError, AttributeError, TypeError, ValueError) as error:
            raise RuntimeError('P4 committed stage attempt invalid') from error
        allowed[table] = selected
    return allowed if profiles else set(allowed)


def expected_stage_tables(*, profiles=False):
    """Read committed, immutable PostgreSQL attempts; no candidate from Vertica."""
    db_id = subprocess.run(
        ['docker', 'compose', '-p', 'etl-ai-trial', '-f', str(ROOT / 'compose.yaml'),
         'ps', '-q', 'db'], capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r'[0-9a-f]{12,64}', db_id):
        raise RuntimeError('P4 trial database unavailable for stage audit')
    result = subprocess.run(
        ['docker', 'exec', db_id, 'psql', '-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1',
         '-U', 'etl_ai', '-d', 'etl_ai', '-c', STAGE_CATALOG_QUERY],
        capture_output=True, text=True, check=True)
    if len(result.stdout) > 4 * 1024 * 1024:
        raise RuntimeError('P4 stage audit catalog oversized')
    try:
        rows = json.loads(result.stdout)
    except (TypeError, ValueError) as error:
        raise RuntimeError('P4 stage audit catalog invalid') from error
    return stage_tables_from_rows(rows, profiles=profiles)


def ensure_tables(allowed_stage=()):
    if isinstance(allowed_stage, dict):
        allowed_profiles = allowed_stage
    elif not allowed_stage:
        allowed_profiles = {}
    else:
        raise RuntimeError('P4 stage profiles required for physical audit')
    for schema in SCHEMAS:
        if count("SELECT COUNT(*) FROM v_catalog.schemata WHERE schema_name='" +
                 schema + "';") == 0:
            roles.admin('CREATE SCHEMA ' + schema + ';', private_sql=True)
        if count("SELECT COUNT(*) FROM v_catalog.schemata WHERE schema_name='" +
                 schema + "' AND schema_owner='dbadmin';") != 1:
            raise RuntimeError('P4 runtime schema owner mismatch')
    actual = catalog_tables()
    expected = {schema + '.' + name for schema, name in TABLE_DDL}
    dynamic = {name.removeprefix(STAGE + '.') for name in actual - expected}
    if (actual - expected != {STAGE + '.' + name for name in dynamic}
            or not dynamic <= set(allowed_profiles)):
        raise RuntimeError('unexpected object in P4 runtime schemas')
    for (schema, name), statement in TABLE_DDL.items():
        if schema + '.' + name not in actual:
            roles.admin(statement, private_sql=True)
    if catalog_tables() != expected | {STAGE + '.' + name for name in dynamic}:
        raise RuntimeError('P4 runtime table set mismatch')
    if count("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema IN "
             "('etl_ai_p4_runtime','etl_ai_p4_synthetic','etl_ai_p4_customer','etl_ai_p4_decimal') "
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
    for table in dynamic:
        value = roles.admin("SELECT column_name||'|'||LOWER(data_type)||'|'||is_nullable "
                            "FROM v_catalog.columns WHERE table_schema='" + STAGE +
                            "' AND table_name='" + table + "' ORDER BY ordinal_position;")
        expected_columns = (DECIMAL_STAGE_COLUMNS if
                            allowed_profiles[table] in {DECIMAL, DECIMAL_ZERO} else STAGE_COLUMNS)
        if tuple(tuple(line.split('|')) for line in value.splitlines()) != expected_columns:
            raise RuntimeError('P4 stage column contract mismatch')
        if count("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema='" + STAGE +
                 "' AND table_name='" + table + "' AND owner_name='dbadmin';") != 1:
            raise RuntimeError('P4 stage table owner mismatch')
    for scope in ('etl_ai_p4_synthetic.copied',
                  'etl_ai_p4_customer.region_counts',
                  'etl_ai_p4_decimal.raw_rows'):
        if count("SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard "
                 "WHERE scope='" + scope + "';") == 0:
            roles.admin("INSERT INTO etl_ai_p4_runtime.write_guard VALUES "
                        "('" + scope + "',0); COMMIT;", private_sql=True)
    if count('SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard;') != 3:
        raise RuntimeError('P4 runtime guard count mismatch')
    for schema, table in TABLE_DDL:
        if (schema, table) != (RUNTIME, 'write_guard') and count(
                'SELECT COUNT(*) FROM ' + schema + '.' + table + ';') != 0:
            raise RuntimeError('P4 runtime target already contains data')
    return dynamic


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


def expected_grants(stage_tables=()):
    expected = {(private.ROLES[role], kind, schema, name): value
                for (role, kind, schema, name), value in PRIVILEGES.items()}
    for username in private.ROLES.values():
        expected[(username, 'RESOURCEPOOL', '', 'general')] = {'USAGE'}
    for table in stage_tables:
        if not re.fullmatch(r'stg_[0-9a-f]{32}', table):
            raise RuntimeError('P4 stage grant name invalid')
        expected[(private.ROLES['runner'], 'TABLE', STAGE, table)] = {'SELECT', 'INSERT'}
        expected[(private.ROLES['verifier'], 'TABLE', STAGE, table)] = {'SELECT'}
    return expected


def ensure_grants(stage_tables=()):
    expected = expected_grants(stage_tables)
    for key, rights in catalog_grants().items():
        if key not in expected or not rights <= expected[key]:
            raise RuntimeError('unexpected preexisting P4 dedicated user grant')
    for (role, object_type, schema, name), privileges in PRIVILEGES.items():
        user = private.ROLES[role]
        target = 'SCHEMA ' + name if object_type == 'SCHEMA' else 'TABLE ' + schema + '.' + name
        roles.admin('GRANT ' + ','.join(sorted(privileges)) + ' ON ' + target +
                    ' TO ' + user + ';', private_sql=True)
    for table in stage_tables:
        target = 'TABLE ' + STAGE + '.' + table
        roles.admin('GRANT SELECT,INSERT ON ' + target + ' TO ' +
                    private.ROLES['runner'] + ';', private_sql=True)
        roles.admin('GRANT SELECT ON ' + target + ' TO ' +
                    private.ROLES['verifier'] + ';', private_sql=True)


def verify_grants(stage_tables=()):
    if catalog_grants() != expected_grants(stage_tables):
        raise RuntimeError('P4 dedicated user grant matrix mismatch')
    if count("SELECT COUNT(*) FROM v_catalog.grants WHERE object_type='SCHEMA' "
             "AND object_name='etl_ai_p4_stage' AND grantee NOT IN "
             "('dbadmin','etl_ai_trial_runner','etl_ai_trial_verifier');"):
        raise RuntimeError('P4 staging schema has unexpected grantee')
    if count("SELECT COUNT(*) FROM v_catalog.grants WHERE object_type='TABLE' "
             "AND object_schema='etl_ai_p4_stage' AND grantee NOT IN "
             "('dbadmin','etl_ai_trial_runner','etl_ai_trial_verifier');"):
        raise RuntimeError('P4 stage table has unexpected grantee')


def access(role, sql, *, allowed):
    username = private.ROLES[role]
    password = private.read(role)
    result = subprocess.run(['docker', 'exec', '-i', LAB, 'python3', '-c', USER_CODE,
                             username], input=password + b'\n' + sql.encode(),
                            capture_output=True, timeout=40, check=False)
    expected = b'ALLOWED' if allowed else b'DENIED'
    if result.returncode or result.stdout != expected:
        raise RuntimeError('P4 role privilege probe failed for ' + role)


def verify_access(stage_tables=()):
    guard_update = ("UPDATE etl_ai_p4_runtime.write_guard SET generation=generation+1 "
                    "WHERE scope='etl_ai_p4_synthetic.copied'; ROLLBACK;")
    target_insert = ("INSERT INTO etl_ai_p4_synthetic.copied VALUES "
                     "('001',10.25,'probe','probe',1); ROLLBACK;")
    customer_insert = ("INSERT INTO etl_ai_p4_customer.region_counts VALUES "
                       "('北區',1,'probe','probe',1); ROLLBACK;")
    decimal_insert = ("INSERT INTO etl_ai_p4_decimal.raw_rows VALUES "
                      "('A1','G1',10.25,2,'probe','probe',1); ROLLBACK;")
    fence_insert = ("INSERT INTO etl_ai_p4_runtime.fenced_runs VALUES "
                    "('probe','probe','probe'); ROLLBACK;")
    checks = [
        ('runner', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', True),
        ('runner', guard_update, True),
        ('runner', target_insert, True),
        ('runner', customer_insert, True),
        ('runner', decimal_insert, True),
        ('runner', fence_insert, False),
        ('runner', 'UPDATE etl_ai_p4_runtime.batch_ledger SET row_count=0;', False),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.fenced_runs;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_synthetic.copied;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_customer.region_counts;', True),
        ('verifier', 'SELECT COUNT(*) FROM etl_ai_p4_decimal.raw_rows;', True),
        ('verifier', target_insert, False),
        ('verifier', customer_insert, False),
        ('verifier', decimal_insert, False),
        ('verifier', 'UPDATE etl_ai_p4_runtime.write_guard SET generation=1;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.fenced_runs;', True),
        ('fencer', guard_update, True),
        ('fencer', fence_insert, True),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_synthetic.copied;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_customer.region_counts;', False),
        ('fencer', 'SELECT COUNT(*) FROM etl_ai_p4_decimal.raw_rows;', False),
    ]
    for role in private.ROLES:
        checks.append((role,
                       'SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1;',
                       False))
    for table in stage_tables:
        name = STAGE + '.' + table
        columns = count("SELECT COUNT(*) FROM v_catalog.columns WHERE table_schema='" +
                        STAGE + "' AND table_name='" + table + "';")
        if columns not in (2, 4):
            raise RuntimeError('P4 stage access probe column count invalid')
        probe = ("'probe','group',10.25,2" if columns == 4 else
                 "'probe',10.25")
        checks.extend((
            ('runner', 'SELECT COUNT(*) FROM ' + name + ';', True),
            ('verifier', 'SELECT COUNT(*) FROM ' + name + ';', True),
            ('verifier', 'INSERT INTO ' + name + ' VALUES (' + probe +
             '); ROLLBACK;', False),
            ('fencer', 'SELECT COUNT(*) FROM ' + name + ';', False),
        ))
    for role, sql, allowed in checks:
        access(role, sql, allowed=allowed)
    if count('SELECT COUNT(*) FROM etl_ai_p4_runtime.write_guard;') != 3:
        raise RuntimeError('P4 guard row changed by access probe')
    for schema, table in TABLE_DDL:
        if (schema, table) != (RUNTIME, 'write_guard') and count(
                'SELECT COUNT(*) FROM ' + schema + '.' + table + ';') != 0:
            raise RuntimeError('P4 privilege probe left data')
    return len(checks)


def verify_sqlstate_denials():
    """Exercise the P0 T01 forbidden matrix with the actual JDBC SQLSTATE."""
    source = ROOT / 'scripts/P4PrivilegeProbe.java'
    if (not source.is_file() or source.is_symlink() or source.stat().st_size > 16 * 1024
            or hashlib.sha256(source.read_bytes()).hexdigest() != PRIVILEGE_PROBE_DIGEST):
        raise RuntimeError('fixed P4 privilege probe changed')
    total = 0
    for role, expected in (('runner', 5), ('verifier', 3)):
        password = private.read(role)
        name = 'etl-ai-p4-t01-' + secrets.token_hex(5)
        result = subprocess.run([
            'docker', 'run', '--rm', '-i', '--pull=never', '--name', name,
            '--network', 'container:' + LAB, '--read-only', '--user', '10001:10001',
            '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
            '--pids-limit', '128', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges:true',
            '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
            '-v', f'{source}:/probe/P4PrivilegeProbe.java:ro,z',
            '--entrypoint', 'java', 'sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4',
            '-Xmx192m', '-Duser.home=/tmp', '-Djava.net.preferIPv4Stack=true',
            '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar',
            '/probe/P4PrivilegeProbe.java', role,
        ], input=password + b'\n', capture_output=True, timeout=150, check=False)
        if result.returncode:
            raise RuntimeError('P4 T01 JDBC privilege probe failed for ' + role +
                               '; output withheld')
        try:
            outcome = json.loads(result.stdout)
        except (ValueError, UnicodeError) as error:
            raise RuntimeError('P4 T01 privilege result malformed') from error
        if outcome != {'status': 'DENIED_42501', 'role': role, 'checks': expected}:
            raise RuntimeError('P4 T01 privilege result mismatch')
        total += expected
    return total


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
            stage_tables = ensure_tables(expected_stage_tables(profiles=True))
            ensure_grants(stage_tables)
            verify_grants(stage_tables)
            before_tables = catalog_tables()
            before_grants = catalog_grants()
            before_p0 = roles.admin('SELECT (SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.batch_ledger),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_customer_counts),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_rows),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_groups);')
            checked = verify_access(stage_tables)
            denied = verify_sqlstate_denials()
            after_p0 = roles.admin('SELECT (SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.batch_ledger),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_customer_counts),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_rows),(SELECT COUNT(*) FROM '
                'etl_ai_p0_20261028.target_groups);')
            if (catalog_tables() != before_tables or catalog_grants() != before_grants
                    or before_p0 != after_p0):
                raise RuntimeError('P4 T01 probe changed protected inventory')
            if violation.is_set():
                raise RuntimeError('P4 schema memory floor breached')
            return {'status': 'PASS', 'schema': list(SCHEMAS),
                    'tables': sorted([schema + '.' + name for schema, name in TABLE_DDL] +
                                     [STAGE + '.' + name for name in stage_tables]),
                    'privilege_checks': checked,
                    'sqlstate_42501_denials': denied,
                    'protected_inventory': 'UNCHANGED',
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
    except (RuntimeError, TypeError, OSError, subprocess.SubprocessError) as error:
        print('P4 schema provisioning refused: ' + str(error), file=__import__('sys').stderr)
        raise SystemExit(1) from None
