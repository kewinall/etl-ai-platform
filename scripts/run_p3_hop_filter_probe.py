"""Run one synthetic FILTER in a networkless Hop 2.12 container."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
expected = {
    'null': ['1'],
    'not_null': ['2', '3', '4', '5', '6', '7', '8', '9'],
    'empty': ['2'],
    'le': ['2', '3', '5'],
    'gt': ['4', '6', '7', '8', '9'],
    'and': ['5'],
    'unicode': ['8'],
    'ne': ['2', '3', '4', '6', '7', '8', '9'],
}
if case not in expected:
    raise SystemExit('unknown case')
fixture = Path('/fixtures/semantics.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != 'd67a53da095c4bfe9ee8b3ac22d417368061e65fb84fa927f3ceaeeff650a5e2':
    raise SystemExit('fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/filter_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/filter_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['9']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'FILTER {case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/filter_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
if not rows or rows[0] != ['id', 'text'] or [row[0] for row in rows[1:]] != expected[case]:
    raise SystemExit(f'FILTER {case} output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 9, 'output_rows': len(rows)-1,
                  'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
