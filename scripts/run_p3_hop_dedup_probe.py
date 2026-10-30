"""Run one fixed synthetic dedup probe under isolated Hop 2.12."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

name = sys.argv[1]
if name not in {'normal', 'descending', 'multi_key', 'tie',
                'null_reject', 'null_group', 'empty'}:
    raise SystemExit('unknown dedup probe')
manifest = json.loads(Path(f'/probes/{name}.json').read_text())
body = {key: value for key, value in manifest.items() if key != 'manifest_digest'}
encoded = json.dumps(body, sort_keys=True, separators=(',', ':'),
                     ensure_ascii=False, allow_nan=False).encode()
if hashlib.sha256(encoded).hexdigest() != manifest['manifest_digest']:
    raise SystemExit('dedup manifest changed')
hpl = Path(f'/probes/{name}.hpl')
source = Path(f'/probes/{name}.source')
if (hashlib.sha256(hpl.read_bytes()).hexdigest() != manifest['hpl_sha256']
        or hashlib.sha256(source.read_bytes()).hexdigest() != manifest['source_sha256']):
    raise SystemExit('dedup HPL/source changed')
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
    f'--parameters=SOURCE_FILE={source},OUTPUT_BASE=/results/{name}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
if name in {'tie', 'null_reject'}:
    expected = 'DEDUP_UNRESOLVED_TIE' if name == 'tie' else 'DEDUP_NULL_KEY'
    if result.returncode == 0 or expected not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'{name} was not rejected as {expected}')
    print(json.dumps({'case': name, 'rejected': expected,
                      'hop_exit_code': result.returncode, 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != [str(manifest['source_row_count'])]:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{name} Hop failed: exit={result.returncode}, source={counts}')
if name == 'empty' and not Path(f'/results/{name}.csv').exists():
    print(json.dumps({'case': name, 'source_rows': 0, 'output_rows': 0,
                      'network': 'none', 'database_metadata': False,
                      'status': 'PASS'}))
    raise SystemExit(0)
with Path(f'/results/{name}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
expected = {
    'normal': [['customer_id', 'priority', 'payload'],
               ['A', '1', 'early'], ['B', '1', 'one']],
    'descending': [['customer_id', 'priority', 'payload'],
                   ['A', '2', 'late'], ['B', '2', 'two']],
    'multi_key': [['customer_id', 'priority', 'payload'],
                  ['A', '1', 'x'], ['A', '1', 'y'], ['B', '2', 'x']],
    'null_group': [['customer_id', 'priority', 'payload'],
                   ['__P3_NULL__', '1', 'first']],
    'empty': [],
}[name]
if rows != expected:
    raise SystemExit(f'{name} P2 oracle mismatch: {rows!r}')
print(json.dumps({'case': name, 'source_rows': manifest['source_row_count'],
                  'output_rows': max(0, len(rows)-1), 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
