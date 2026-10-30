"""Run one synthetic SORT probe in a networkless pinned Hop container."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
orders = {
    'asc_last': ['2', '3', '5', '4', '6', '7', '9', '8', '1'],
    'desc_first': ['1', '8', '9', '7', '6', '4', '5', '3', '2'],
    'desc_last': ['8', '9', '7', '6', '4', '5', '3', '2', '1'],
    'tie_customer': ['C001', '__P3_NULL__', 'C005', 'C003', 'C004'],
}
if case not in orders:
    raise SystemExit('unknown case')
dataset = 'customer' if case == 'tie_customer' else 'semantics'
fixture = Path(f'/fixtures/{dataset}.csv')
expected_hash = {'customer': '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
                 'semantics': 'd67a53da095c4bfe9ee8b3ac22d417368061e65fb84fa927f3ceaeeff650a5e2'}
if hashlib.sha256(fixture.read_bytes()).hexdigest() != expected_hash[dataset]:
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
    'org.apache.hop.run.HopRun', f'--file=/probes/sort_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/sort_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
expected_count = 5 if dataset == 'customer' else 9
if result.returncode or counts != [str(expected_count)]:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'SORT {case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/sort_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
if dataset == 'customer':
    if rows[0] != ['area', 'customer_id'] or [r[1] for r in rows[1:]] != orders[case]:
        raise SystemExit(f'SORT {case} output mismatch: {rows!r}')
else:
    values = {'1': '__P3_NULL__', '2': '', '3': ' ', '4': 'NULL', '5': 'A',
              '6': r'\N', '7': 'a,"b\nc', '8': '😀', '9': '\ue000'}
    expected_rows = [['id', 'text']] + [[key, values[key]] for key in orders[case]]
    if rows != expected_rows:
        raise SystemExit(f'SORT {case} output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': expected_count,
                  'output_rows': len(rows)-1, 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
