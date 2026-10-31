"""Run one byte-verified staging-only Hop probe inside an isolated network.

The P0 runner password arrives on stdin and exists only in the worker's tmpfs.
No final table, ledger, or grant is touched by this process.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def main():
    case = sys.argv[1] if len(sys.argv) == 2 else None
    if case not in {'csv', 'xlsx', 'bad_type'}:
        raise RuntimeError('unsupported staging case')
    folder = Path('/bundle') / case
    record = json.loads((folder / 'binding.json').read_text())
    hpl = folder / 'bound.hpl'
    source = folder / 'source'
    if (hashlib.sha256(hpl.read_bytes()).hexdigest() != record['bound_hpl_sha256']
            or hashlib.sha256(source.read_bytes()).hexdigest()
            != record['source_bindings'][0]['source_sha256']
            or record['staging_only'] is not True
            or record['final_write_authorized'] is not False
            or record['staging_schema'] != 'etl_ai_p4_trial'
            or record['staging_connection'] != 'p4_staging'
            or not re.fullmatch(r'stg_[0-9a-f]{32}', record['staging_table'])):
        raise RuntimeError('staging bundle changed')
    password = sys.stdin.readline(129).rstrip('\n')
    if not 1 <= len(password) <= 128 or '\r' in password:
        raise RuntimeError('runner credential invalid')
    config = Path('/tmp/hop-config')
    config.mkdir(mode=0o700)
    (config / 'hop-config.json').write_text(json.dumps({'variables': [
        {'name': 'HOP_EMPTY_STRING_DIFFERS_FROM_NULL', 'value': 'Y'},
        {'name': 'HOP_AGGREGATION_ALL_NULLS_ARE_ZERO', 'value': 'N'},
        {'name': 'HOP_AGGREGATION_MIN_NULL_IS_VALUED', 'value': 'N'},
    ]}))
    local = json.loads(Path('/fixtures/metadata/local.json').read_text())
    metadata = {'pipeline-run-configuration': [local], 'rdbms': [{
        'name': 'p4_staging', 'rdbms': {'VERTICA5': {
            'databaseName': 'AIServer', 'pluginId': 'VERTICA5',
            'pluginName': 'Vertica 5', 'accessType': 0,
            'hostname': 'vertica-lab', 'port': '5433',
            'username': 'etl_ai_p0_runner', 'password': password,
            'attributes': {'EXTRA_OPTION_VERTICA5.TLSmode': 'disable'},
        }}}]}
    target = Path('/tmp/metadata.json')
    target.write_text(json.dumps(metadata))
    target.chmod(0o600)
    os.environ['HOP_CONFIG_FOLDER'] = str(config)
    os.environ['HOP_PLUGIN_BASE_FOLDERS'] = '/opt/hop/plugins'
    command = [
        'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
        '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
        '-DHOP_SHARED_JDBC_FOLDERS=/opt/hop/lib/jdbc',
        '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
        '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
        'org.apache.hop.run.HopRun', f'--file={hpl}',
        f'--metadata-export={target}', '--runconfig=local', '--level=DETAILED',
        f'--parameters=SOURCE_FILE={source}',
    ]
    result = subprocess.run(command, cwd='/opt/hop', text=True,
                            capture_output=True, timeout=120, check=False)
    logs = (result.stdout + result.stderr).replace(password, '<REDACTED>')
    password = ''
    target.unlink()
    source_counts = re.findall(
        r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
        logs)
    output_counts = re.findall(
        r'P3 controlled APPEND draft\.0 - Finished processing \(I=\d+, O=\d+, '
        r'R=(\d+), W=\d+,', logs)
    source_ok = (len(source_counts) == 1
                 and int(source_counts[0]) == record['source_row_count'])
    if case == 'bad_type':
        ok = result.returncode != 0 and source_ok and 'CAST_INTEGER_OVERFLOW' in logs
        output_rows = None
    else:
        ok = result.returncode == 0 and source_ok and len(output_counts) == 1
        output_rows = int(output_counts[0]) if len(output_counts) == 1 else None
    print(json.dumps({'case': case, 'status': 'PASS' if ok else 'FAIL',
                      'hop_exit': result.returncode,
                      'hop_source_rows': int(source_counts[0]) if len(source_counts) == 1 else None,
                      'hop_output_rows': output_rows,
                      'rejected': case == 'bad_type' and ok,
                      'staging_only': True, 'final_write': False}))
    if not ok:
        raise RuntimeError('Hop staging row-count or rejection gate failed')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print('P4 Vertica staging worker refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
