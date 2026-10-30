"""Execute one fixed synthetic LEFT JOIN probe in isolated Hop 2.12."""
import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

name = sys.argv[1]
known = {'many_to_one', 'one_to_many', 'one_to_one', 'right_duplicate',
         'left_duplicate', 'left_empty', 'right_empty'}
if name not in known:
    raise SystemExit('unknown join probe')
manifest = json.loads(Path(f'/probes/{name}.json').read_text())
body = {key: value for key, value in manifest.items() if key != 'manifest_digest'}
encoded = json.dumps(body, sort_keys=True, separators=(',', ':'),
                     ensure_ascii=False, allow_nan=False).encode()
if hashlib.sha256(encoded).hexdigest() != manifest['manifest_digest']:
    raise SystemExit('join manifest changed')
hpl = Path(f'/probes/{name}.hpl')
left, right = Path(f'/probes/{name}.left'), Path(f'/probes/{name}.right')
if (hashlib.sha256(hpl.read_bytes()).hexdigest() != manifest['hpl_sha256']
        or hashlib.sha256(left.read_bytes()).hexdigest() != manifest['left']['source_sha256']
        or hashlib.sha256(right.read_bytes()).hexdigest() != manifest['right']['source_sha256']):
    raise SystemExit('join HPL/source changed')
config = Path('/tmp/hop-config')
config.mkdir(mode=0o700)
(config / 'hop-config.json').write_text(json.dumps({'variables': [
    {'name': 'HOP_EMPTY_STRING_DIFFERS_FROM_NULL', 'value': 'Y'},
    {'name': 'HOP_AGGREGATION_ALL_NULLS_ARE_ZERO', 'value': 'N'},
    {'name': 'HOP_AGGREGATION_MIN_NULL_IS_VALUED', 'value': 'N'},
]}))
metadata = Path('/tmp/metadata.json')
metadata.write_text(json.dumps({'pipeline-run-configuration': [
    json.loads(Path('/fixtures/metadata/local.json').read_text())]}))
os.environ['HOP_CONFIG_FOLDER'] = str(config)
os.environ['HOP_PLUGIN_BASE_FOLDERS'] = '/opt/hop/plugins'
command = [
    'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
    '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
    '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
    '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
    'org.apache.hop.run.HopRun', f'--file=/probes/{name}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=LEFT_SOURCE_FILE={left},RIGHT_SOURCE_FILE={right},OUTPUT_BASE=/results/{name}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
if name in {'right_duplicate', 'left_duplicate'}:
    expected = 'JOIN_RIGHT_NOT_UNIQUE' if name == 'right_duplicate' else 'JOIN_LEFT_NOT_UNIQUE'
    if result.returncode == 0 or expected not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'{name} was not rejected')
    print(json.dumps({'case': name, 'rejected': expected,
                      'hop_exit_code': result.returncode, 'status': 'PASS'}))
    raise SystemExit(0)
if result.returncode:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{name} Hop failed: exit={result.returncode}')
output = Path(f'/results/{name}.csv')
with output.open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
header = ['c_customer_id', 'c_region', 'c_amount', 'r_region', 'r_label',
          manifest['trace_fields']['left'], manifest['trace_fields']['right']]
normal = [
    ['C1', 'A', '1.00', 'A', 'Alpha', '0', '0'],
    ['C2', 'A', '2.00', 'A', 'Alpha', '1', '0'],
    ['C3', 'B', '3.00', 'B', 'Beta', '2', '1'],
    ['C4', '__P3_NULL__', '4.00', '__P3_NULL__', '__P3_NULL__', '3', '__P3_NULL__'],
    ['C5', 'Z', '5.00', '__P3_NULL__', '__P3_NULL__', '4', '__P3_NULL__'],
]
expected = {
    'many_to_one': normal,
    'one_to_many': [['C1', 'A', '1.00', 'A', 'Alpha', '0', '0'],
                    ['C1', 'A', '1.00', 'A', 'Alternate', '0', '1'],
                    ['C3', 'B', '3.00', 'B', 'Beta', '1', '2']],
    'one_to_one': [['C1', 'A', '1.00', 'A', 'Alpha', '0', '0'],
                   ['C3', 'B', '3.00', 'B', 'Beta', '1', '1']],
    'left_empty': [],
    'right_empty': [[row[0], row[1], row[2], '__P3_NULL__', '__P3_NULL__',
                     row[5], '__P3_NULL__']
                    for row in normal],
}[name]
if rows and rows[0] != header:
    raise SystemExit(f'{name} header mismatch: {rows[0]!r}')
actual = rows[1:] if rows else []
if sorted(actual) != sorted(expected):
    raise SystemExit(f'{name} P2 oracle mismatch: {actual!r}')
print(json.dumps({'case': name, 'left_rows': manifest['left']['source_row_count'],
                  'right_rows': manifest['right']['source_row_count'],
                  'output_rows': len(actual), 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
