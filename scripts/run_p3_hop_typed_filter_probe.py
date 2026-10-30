"""Run pinned typed FILTER HPL and compare all output fields to fixed rows."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
expected_ids = {
    'decimal_gt': ['1', '4'], 'int_le': ['2', '4'],
    'boolean_eq': ['1', '4'], 'boolean_false': ['2'],
    'int_eq_min': ['2'], 'decimal_eq_max': ['1'], 'date_ge': ['2', '4'],
    'datetime_le': ['1', '2'], 'datetime_gt_micro': ['4'], 'is_null': ['3'],
    'not_null': ['1', '2', '4'], 'and': ['4'], 'unicode': ['4'],
}
if case not in expected_ids:
    raise SystemExit('unknown typed FILTER case')
fixture = Path('/fixtures/typed_mixed.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != 'f3c4ee3e210ec45c85315b18091e6fbc89662c13ee3db584120a9c81ab20cb7c':
    raise SystemExit('typed source fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/typed_filter_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/typed_filter_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['4']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/typed_filter_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
header = ['row_id', 'n', 'amount', 'flag', 'day', 'event_time', 'memo']
known = {
    '1': ['1', '9223372036854775807', '123456789012345678901234567890123456.78',
          'true', '2024-02-29', '2026-10-29T08:00:00+08:00', r'\N'],
    '2': ['2', '-9223372036854775808', '0.00', 'false', '2026-10-30',
          '2026-10-29T08:00:00+08:00', ''],
    '3': ['3', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__',
          '__P3_NULL__', '__P3_NULL__'],
    '4': ['4', '2', '10.25', 'true', '2026-01-01',
          '2026-10-29T08:00:00.123456+08:00', '北區'],
}
expected = [header] + [known[identifier] for identifier in expected_ids[case]]
if rows != expected:
    raise SystemExit(f'{case} typed FILTER mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 4, 'output_rows': len(rows)-1,
                  'types': ['STRING','INT64','DECIMAL','BOOLEAN','DATE','DATETIME'],
                  'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
