"""Execute pinned typed SORT HPL and verify full stable ordered rows."""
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
    'decimal_asc_last': list('edhcgabf'),
    'decimal_desc_first': list('fabcghde'),
    'int_asc_last': list('cedhgbaf'),
    'boolean_asc_last': list('cegabdhf'),
    'date_desc_first': list('fabhdecg'),
    'datetime_asc_last': list('hedcgabf'),
    'datetime_desc_first': list('fbacgdeh'),
    'multi': list('edhgcabf'),
    'unicode': list('efdgcbha'),
}
if case not in expected_ids:
    raise SystemExit('unknown typed SORT case')
fixture = Path('/fixtures/typed_sort.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != 'd52a91ae8869d8f2a4c024828d33ed77bd43a2638cb3090d6d4f3c3170708dc5':
    raise SystemExit('typed SORT fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/typed_sort_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/typed_sort_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['8']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/typed_sort_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
header = ['row_id', 'n', 'amount', 'flag', 'day', 'event_time', 'memo']
maximum = '123456789012345678901234567890123456.78'
known = {
    'a': ['a', '9223372036854775807', maximum, 'true', '2026-10-30',
          '2026-11-01T01:30:00-04:00', '甲'],
    'b': ['b', '9223372036854775806', maximum, 'true', '2026-10-30',
          '2026-11-01T01:30:00-05:00', '乙'],
    'c': ['c', '-9223372036854775808', '10.25', 'false', '2024-02-29',
          '2026-10-30T23:00:00-04:00', '丙'],
    'd': ['d', '0', '0.00', 'true', '2026-01-01',
          '2026-10-30T22:00:00-04:00', ''],
    'e': ['e', '-1', '-10.25', 'false', '2026-01-01',
          '2026-10-30T21:00:00-04:00', '__P3_NULL__'],
    'f': ['f', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__',
          '__P3_NULL__', '__P3_NULL__', '__P3_NULL__'],
    'g': ['g', '2', '10.25', 'false', '2024-02-29',
          '2026-10-30T23:00:00-04:00', '丁'],
    'h': ['h', '1', '10.24', 'true', '2026-10-30',
          '2026-10-30T20:00:00-04:00', '戊'],
}
expected = [header] + [known[identifier] for identifier in expected_ids[case]]
if rows != expected:
    raise SystemExit(f'{case} typed SORT mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 8, 'output_rows': len(rows)-1,
                  'types': ['STRING','INT64','DECIMAL','BOOLEAN','DATE','DATETIME'],
                  'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
