"""Execute one fixed bound Hop pipeline into an isolated H2 staging table."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
if case not in {'csv', 'xlsx', 'bad_type', 'customer_csv', 'customer_xlsx'}:
    raise SystemExit('unsupported staging probe')
folder = Path('/bundle') / case
record = json.loads((folder / 'binding.json').read_text())
hpl = folder / 'bound.hpl'
source = folder / 'source'
if (hashlib.sha256(hpl.read_bytes()).hexdigest() != record['bound_hpl_sha256']
        or record['staging_only'] is not True
        or record['final_write_authorized'] is not False
        or not re.fullmatch(r'stg_[0-9a-f]{32}', record['staging_table'])
        or record['staging_schema'] != 'etl_ai_p4_trial'
        or record['staging_connection'] != 'p4_staging'):
    raise SystemExit('staging binding changed')
fields = record['target_spec']['fields']
if (not fields or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}',
                                       field['name']) for field in fields)
        or len({field['name'] for field in fields}) != len(fields)):
    raise SystemExit('staging fields invalid')
columns_map = record['staging_columns']
if (len(columns_map) != len(fields)
        or any(item != {'position': position, 'stream_name': field['name'],
                        'staging_column': f'c{position:04d}'}
               for position, (item, field) in enumerate(zip(columns_map, fields, strict=True), 1))):
    raise SystemExit('staging column mapping changed')
schema = record['staging_schema']
table = record['staging_table']
columns = ','.join(item['staging_column'] + ' VARCHAR(4000)' for item in columns_map)
url = 'jdbc:h2:file:/tmp/p4stage'
jar = '/opt/hop/lib/jdbc/h2-2.2.224.jar'


def sql(statement):
    result = subprocess.run(
        ['java', '-cp', jar, 'org.h2.tools.Shell', '-url', url, '-user', 'sa',
         '-password', '', '-sql', statement], text=True, capture_output=True,
        timeout=30, check=False)
    if result.returncode != 0 or 'Error:' in result.stdout + result.stderr:
        print((result.stdout + result.stderr)[-4000:], file=sys.stderr)
        raise RuntimeError('isolated H2 staging SQL failed')
    return result.stdout


sql(f'CREATE SCHEMA {schema}; CREATE TABLE {schema}.{table} ({columns});')
config = Path('/tmp/hop-config')
config.mkdir(mode=0o700)
(config / 'hop-config.json').write_text(json.dumps({'variables': [
    {'name': 'HOP_EMPTY_STRING_DIFFERS_FROM_NULL', 'value': 'Y'},
    {'name': 'HOP_AGGREGATION_ALL_NULLS_ARE_ZERO', 'value': 'N'},
    {'name': 'HOP_AGGREGATION_MIN_NULL_IS_VALUED', 'value': 'N'},
]}))
local = json.loads(Path('/fixtures/metadata/local.json').read_text())
metadata = {'pipeline-run-configuration': [local],
            'rdbms': [{'name': 'p4_staging', 'rdbms': {'H2': {
                'databaseName': '/tmp/p4stage', 'pluginId': 'H2',
                'pluginName': 'H2', 'accessType': 0, 'hostname': '',
                'port': '', 'username': 'sa', 'password': '',
                'attributes': {}}}}]}
target = Path('/tmp/metadata.json')
target.write_text(json.dumps(metadata))
os.environ['HOP_CONFIG_FOLDER'] = str(config)
os.environ['HOP_PLUGIN_BASE_FOLDERS'] = '/opt/hop/plugins'
command = [
    'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
    '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
    '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
    '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
    'org.apache.hop.run.HopRun', f'--file={hpl}',
    f'--metadata-export={target}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={source}',
]
result = subprocess.run(command, cwd='/opt/hop', text=True, capture_output=True,
                        timeout=120, check=False)
logs = result.stdout + result.stderr
source_counts = re.findall(
    r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
    logs)
output_counts = re.findall(
    r'P3 controlled APPEND draft\.0 - Finished processing \(I=\d+, O=\d+, '
    r'R=(\d+), W=\d+,', logs)
if case == 'bad_type':
    if (result.returncode == 0 or len(source_counts) != 1
            or int(source_counts[0]) != record['source_row_count']
            or 'ERROR' not in logs or 'CAST_INTEGER_OVERFLOW' not in logs):
        print(logs[-16000:], file=sys.stderr)
        raise SystemExit('invalid source was not rejected by Hop')
    readback = sql(f'SELECT COUNT(*) FROM {schema}.{table};')
    match = re.search(r'\b(\d+)\b', readback)
    if not match or int(match[1]) != 0:
        raise SystemExit('failed Hop run left staging rows')
    print(json.dumps({'case': case, 'status': 'PASS', 'source_rows': int(source_counts[0]),
                      'staging_rows': 0, 'rejected': True, 'final_write': False}))
    raise SystemExit(0)
if (result.returncode != 0 or len(source_counts) != 1
        or int(source_counts[0]) != record['source_row_count']
        or len(output_counts) != 1):
    print(logs[-16000:], file=sys.stderr)
    raise SystemExit('Hop staging row-count gate failed')
readback = sql(f'SELECT COUNT(*) FROM {schema}.{table};')
match = re.search(r'\b(\d+)\b', readback)
if not match or int(match[1]) != int(output_counts[0]):
    raise SystemExit('staging count differs from Hop output')
def count_where(condition):
    output = sql(f'SELECT COUNT(*) FROM {schema}.{table} WHERE {condition};')
    found = re.search(r'\b(\d+)\b', output)
    if not found:
        raise SystemExit('staging oracle readback unavailable')
    return int(found[1])


if case == 'csv':
    oracle = (count_where("c0001='1' AND c0004='123456789012345678901234567890123456.78'"
                          " AND c0013='10.3'") == 1
              and count_where("c0001='2' AND c0002 IS NULL AND c0004 IS NULL") == 1)
elif case == 'xlsx':
    oracle = (count_where("c0001='2' AND c0007='' AND c0003='0.00'") == 1
              and count_where("c0001='4' AND c0007='北區'") == 1
              and count_where("c0001='3'") == 0)
else:
    oracle = (int(source_counts[0]) == 5 and int(output_counts[0]) == 2
              and count_where("c0001='北區' AND c0002='1'") == 1
              and count_where("c0001='南區' AND c0002='2'") == 1
              and count_where("c0001='北區' AND c0002='2'") == 0)
if not oracle:
    if case == 'csv':
        print(sql(f'SELECT c0001,c0002,c0004,c0013 FROM {schema}.{table} ORDER BY c0001;'),
              file=sys.stderr)
    elif case == 'xlsx':
        print(sql(f'SELECT c0001,c0003,c0007 FROM {schema}.{table} ORDER BY c0001;'),
              file=sys.stderr)
    else:
        print(sql(f'SELECT c0001,c0002 FROM {schema}.{table} ORDER BY c0001;'),
              file=sys.stderr)
    raise SystemExit('staging value oracle failed')
print(json.dumps({'case': case, 'status': 'PASS',
                  'hop_source_rows': int(source_counts[0]),
                  'hop_output_rows': int(output_counts[0]),
                  'staging_rows': int(match[1]), 'staging_only': True,
                  'value_oracle': 'PASS',
                  'database': 'isolated H2', 'network': 'none',
                  'final_write': False}))
