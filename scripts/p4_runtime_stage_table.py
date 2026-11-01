"""Provision one fixed staging table after the P4 started gate.

The trusted host supplies a database-verified scope and validated bundle.
Every external attempt remains UNKNOWN after the table is created; an existing
table is never retried or replaced automatically.
"""
import hashlib
import json
import re
import shutil
from uuid import UUID

import p4_runtime_roles as roles
import p4_runtime_schema as schema
import p4_runtime_secrets as private
from p4_runtime_customer_profile import (
    COLUMNS,
    DECIMAL,
    DECIMAL_ZERO,
    SYNTHETIC,
    profile,
)
from p4_verifier_probe import FLOOR_KIB, inspect, memory_kib

EXPECTED_COLUMNS = COLUMNS[SYNTHETIC]
STAGE_DDL = ' (c0001 VARCHAR(4000), c0002 NUMERIC(18,2));'
DECIMAL_STAGE_DDL = (' (c0001 VARCHAR(4000), c0002 VARCHAR(4000),'
                     ' c0003 NUMERIC(18,2), c0004 INT);')
DECIMAL_COLUMNS = (
    ('c0001', 'varchar(4000)', 't'),
    ('c0002', 'varchar(4000)', 't'),
    ('c0003', 'numeric(18,2)', 't'),
    ('c0004', 'int', 't'),
)


def _destination(scope, envelope, members):
    try:
        run = UUID(scope['run_id'])
        manifest = envelope['manifest']
        table = 'stg_' + run.hex
        expected = {'run_id': str(run), 'staging_schema': schema.STAGE,
                    'staging_table': table}
        if (str(run) != scope['run_id'] or
                any(manifest.get(key) != value for key, value in expected.items()) or
                scope['staging_schema'] != schema.STAGE or
                scope['staging_table'] != table or
                envelope['run_id'] != str(run) or
                envelope['task_id'] != scope['task_id'] or
                envelope['epoch'] != scope['epoch'] or
                manifest['staging_columns'] != COLUMNS[profile(manifest)] or
                manifest['staging_only'] is not True or
                manifest['final_write_authorized'] is not False or
                manifest['manifest_digest'] != scope['staging_manifest_digest'] or
                manifest['manifest_digest'] != hashlib.sha256(json.dumps(
                    {key: value for key, value in manifest.items()
                     if key != 'manifest_digest'}, sort_keys=True,
                    separators=(',', ':'), ensure_ascii=False,
                    allow_nan=False).encode()).hexdigest() or
                manifest['bound_hpl_sha256'] != scope['bound_hpl_sha256'] or
                hashlib.sha256(members['bound.hpl']).hexdigest() !=
                scope['bound_hpl_sha256']):
            raise RuntimeError('P4 stage scope or bundle mismatch')
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise RuntimeError('P4 stage scope or bundle invalid') from error
    return table


def _lab_gate():
    state = inspect()
    if (state['Id'] != schema.LAB_ID or state['Image'] != schema.LAB_IMAGE or
            not state['State']['Running'] or
            state['State'].get('Health', {}).get('Status') != 'healthy' or
            state['HostConfig']['Memory'] != 6 * 1024**3 or
            state['HostConfig']['MemorySwap'] != 6 * 1024**3 or
            memory_kib() < FLOOR_KIB or
            shutil.disk_usage('/home').free < 20 * 1024**3):
        raise RuntimeError('P4 stage resource or lab identity gate failed')


def _grant_rows(table):
    if not re.fullmatch(r'stg_[0-9a-f]{32}', table):
        raise RuntimeError('P4 stage table name invalid')
    query = ("SELECT grantee||'|'||privileges_description FROM v_catalog.grants "
             "WHERE object_type='TABLE' AND object_schema='" + schema.STAGE +
             "' AND object_name='" + table + "' ORDER BY 1;")
    result = roles.admin(query)
    rows = {}
    owner_seen = False
    owner_rights = {'INSERT*', 'SELECT*', 'UPDATE*', 'DELETE*',
                    'ALTER*', 'REFERENCES*', 'DROP*', 'TRUNCATE*'}
    for line in result.splitlines():
        parts = line.split('|')
        if len(parts) != 2 or parts[0] in rows or (parts[0] == 'dbadmin' and owner_seen):
            raise RuntimeError('P4 stage grant catalog malformed')
        rights = {value.strip() for value in parts[1].split(',')}
        if parts[0] == 'dbadmin':
            if rights != owner_rights:
                raise RuntimeError('P4 stage owner privilege mismatch')
            owner_seen = True
            continue
        if '*' in parts[1]:
            raise RuntimeError('P4 stage grant catalog malformed')
        rows[parts[0]] = rights
    return rows


def provision(scope, envelope, members, pulse):
    """Create once, then test exact grants; partial DDL needs reconciliation."""
    table = _destination(scope, envelope, members)
    profile_name = profile(envelope['manifest'])
    _lab_gate()
    pulse()
    name = schema.STAGE + '.' + table
    if roles.admin("SELECT COUNT(*) FROM v_catalog.tables WHERE table_schema='" +
                   schema.STAGE + "' AND table_name='" + table + "';") != '0':
        raise RuntimeError('P4 stage table already exists; reconcile before retry')
    if _grant_rows(table):
        raise RuntimeError('P4 stage preexisting grant requires reconciliation')
    if roles.admin("SELECT schema_owner FROM v_catalog.schemata WHERE schema_name='" +
                   schema.STAGE + "';") != 'dbadmin':
        raise RuntimeError('P4 stage schema owner mismatch')
    pulse()
    roles.admin('CREATE TABLE ' + name + (
        DECIMAL_STAGE_DDL if profile_name in {DECIMAL, DECIMAL_ZERO} else STAGE_DDL),
        private_sql=True)
    pulse()
    roles.admin('GRANT SELECT,INSERT ON TABLE ' + name + ' TO ' +
                private.ROLES['runner'] + ';', private_sql=True)
    roles.admin('GRANT SELECT ON TABLE ' + name + ' TO ' +
                private.ROLES['verifier'] + ';', private_sql=True)
    pulse()
    expected = {private.ROLES['runner']: {'SELECT', 'INSERT'},
                private.ROLES['verifier']: {'SELECT'}}
    if _grant_rows(table) != expected:
        raise RuntimeError('P4 stage grant matrix mismatch; reconcile before retry')
    columns = roles.admin("SELECT column_name||'|'||LOWER(data_type)||'|'||is_nullable "
                          "FROM v_catalog.columns WHERE table_schema='" + schema.STAGE +
                          "' AND table_name='" + table + "' ORDER BY ordinal_position;")
    expected_columns = (DECIMAL_COLUMNS if profile_name in {DECIMAL, DECIMAL_ZERO} else
                        schema.STAGE_COLUMNS)
    if tuple(tuple(line.split('|')) for line in columns.splitlines()) != expected_columns:
        raise RuntimeError('P4 stage physical column mismatch; reconcile before retry')
    if roles.admin("SELECT owner_name FROM v_catalog.tables WHERE table_schema='" +
                   schema.STAGE + "' AND table_name='" + table + "';") != 'dbadmin':
        raise RuntimeError('P4 stage owner mismatch; reconcile before retry')
    probe_values = ("'probe','group',10.25,2" if profile_name in {DECIMAL, DECIMAL_ZERO} else
                    "'probe',10.25")
    checks = [
        ('runner', 'SELECT COUNT(*) FROM ' + name + ';', True),
        ('runner', 'INSERT INTO ' + name + ' VALUES (' + probe_values +
         '); ROLLBACK;', True),
        ('verifier', 'SELECT COUNT(*) FROM ' + name + ';', True),
        ('verifier', 'INSERT INTO ' + name + ' VALUES (' + probe_values +
         '); ROLLBACK;', False),
        ('fencer', 'SELECT COUNT(*) FROM ' + name + ';', False),
        ('fencer', 'INSERT INTO ' + name + ' VALUES (' + probe_values +
         '); ROLLBACK;', False),
    ]
    for role, statement, allowed in checks:
        pulse()
        schema.access(role, statement, allowed=allowed)
    pulse()
    if roles.admin('SELECT COUNT(*) FROM ' + name + ';') != '0':
        raise RuntimeError('P4 stage privilege probe left data; reconcile')
    return {'status': 'STAGE_TABLE_PROVISIONED', 'run_id': scope['run_id'],
            'staging_schema': schema.STAGE, 'staging_table': table,
            'privilege_checks': len(checks), 'external_result': 'UNKNOWN'}
