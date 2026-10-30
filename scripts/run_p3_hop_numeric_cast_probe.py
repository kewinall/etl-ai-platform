"""Run one exact numeric CAST case in an isolated Hop 2.12 container."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
cases = {
    'half_up': ('cast_numeric', None),
    'half_even': ('cast_numeric', None),
    'rounding_error': ('cast_numeric', 'CAST_DECIMAL_ROUNDING_REQUIRED row=3'),
    'null_rejected': ('cast_numeric', 'CAST_NULL_NOT_ALLOWED row=4 field_index=1'),
    'decimal_overflow': ('cast_overflow', 'CAST_DECIMAL_OVERFLOW row=1'),
    'integer_overflow': ('cast_integer_overflow', 'CAST_INTEGER_OVERFLOW row=1'),
    'integer_invalid': ('cast_integer_invalid', 'CAST_INTEGER_INVALID row=1'),
    'decimal_invalid': ('cast_invalid', 'CAST_DECIMAL_INVALID row=1'),
    'decimal_empty': ('cast_empty', 'CAST_DECIMAL_INVALID row=1'),
}
hashes = {
    'cast_numeric': '22666d032ae61036b615c6df17ab95fedc84c3459b302824d4f840dcaf7bfb2c',
    'cast_overflow': '85c10b732499b07ebd2a777ea2c17171a691c75542af34ced6fb4ca60b12fe62',
    'cast_integer_overflow': 'e86cf5e4c1cd8bfea6d9b8905caabbf6750190fd39b04546d4f3aaabe280ed49',
    'cast_integer_invalid': '7b39504f4f0c302af9c2ed33aa30d0c766a4e682b13d1c5a593b65f1cab6f05f',
    'cast_invalid': 'b02a75fce18203324840df3bf557989fed818bd18e45772a7cdd388df52c313b',
    'cast_empty': '5fe75f22d88f43496ac40ce19e9ce5b80ed0c439b3dc62182a79854918530e4a',
}
if case not in cases:
    raise SystemExit('unknown numeric CAST case')
dataset, expected_error = cases[case]
fixture = Path(f'/fixtures/{dataset}.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != hashes[dataset]:
    raise SystemExit('numeric CAST fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/cast_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/cast_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
if expected_error:
    if result.returncode == 0 or expected_error not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'CAST {case} did not reject as specified')
    print(json.dumps({'case': case, 'rejected': expected_error,
                      'hop_exit_code': result.returncode, 'network': 'none', 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['5']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'CAST {case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/cast_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
maximum = '123456789012345678901234567890123456.78'
expected = [
    ['row_id', 'amount', 'n'],
    ['1', maximum, '9223372036854775807'],
    ['2', '0.00', '-9223372036854775808'],
    ['3', '10.26', '2'],
    ['4', '__P3_NULL__', '__P3_NULL__'],
    ['5', '10.25' if case == 'half_up' else '10.24', '0'],
]
if rows != expected:
    raise SystemExit(f'CAST {case} output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 5, 'output_rows': 5,
                  'exact_decimal_digits': 38, 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
