"""Execute pinned 20-pair Hop CAST HPL and compare exact synthetic results."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
errors = {
    'positive': None,
    'half_even': None,
    'integer_rounding': 'CAST_INTEGER_ROUNDING_REQUIRED row=1',
    'integer_overflow': 'CAST_INTEGER_OVERFLOW row=1',
    'decimal_overflow': 'CAST_DECIMAL_OVERFLOW row=1',
    'string_length': 'CAST_STRING_LENGTH_EXCEEDED row=1',
    'string_bytes': 'CAST_STRING_BYTES_EXCEEDED row=1',
    'boolean_invalid': 'CAST_BOOLEAN_INVALID row=1',
    'date_invalid': 'CAST_DATE_INVALID row=1',
    'datetime_ambiguous': 'CAST_DATETIME_INVALID row=1',
    'decimal_rounding': 'CAST_DECIMAL_ROUNDING_REQUIRED row=1',
    'null_required': 'CAST_NULL_NOT_ALLOWED row=1',
}
hashes = {
    'positive': 'c30bb63d93c29df893cbc76ec4aebf5f131206ee5fe840f80ac6576b31dcfca1',
    'half_even': 'c30bb63d93c29df893cbc76ec4aebf5f131206ee5fe840f80ac6576b31dcfca1',
    'integer_rounding': '68a0f34d5901e992a39fd4c18cb91df6a2a895ef19afc58fb9be7113fc87c628',
    'integer_overflow': '1b90389d6362ee887054cf24646e19eee294ed67f80161ab79ee982ae14ae170',
    'decimal_overflow': '2a430e87adb37465b7dab4b71e65c46b9280ae8a78e0f0ddf0da066cfe140f77',
    'string_length': 'a83d25b2c147cc104623c2bfabc3061c05d53fb8f969a9554d439fcd119a226c',
    'string_bytes': 'e97e3480cf64539a54257a35db1ed2bbf615f2e67d5a595e12735870007aa7bd',
    'boolean_invalid': 'dc8465cec5e4c66e80c36ac94681a214a4bd8248ae9a4999b7ddde5dbe22e170',
    'date_invalid': '26c23b84953b588c577770c37bf6d51e0c938271ecea6ee1b29dab8cf1384d64',
    'datetime_ambiguous': 'c96acbd39f4ac35123ce19ba3626de5d583226ede47671386e2e93dbba8fff21',
    'decimal_rounding': '413a3d612d3318bdabac89be1a6029bfa22575977f86a39c4acaae6b44c3ba7c',
    'null_required': '1bfc4fa3d34a6cc73bcd6a1f8111f46032bd5c20271774efc3e26709f0bfb33a',
}
if case not in errors:
    raise SystemExit('unknown CAST matrix case')
fixture = Path(f'/fixtures/cast_matrix_{case}.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != hashes[case]:
    raise SystemExit('CAST matrix fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/cast_matrix_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/cast_matrix_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
expected_error = errors[case]
if expected_error:
    if result.returncode == 0 or expected_error not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'{case} did not reject as specified')
    print(json.dumps({'case': case, 'rejected': expected_error,
                      'hop_exit_code': result.returncode, 'network': 'none', 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['2']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/cast_matrix_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
header = ['row_id'] + [f'{a}_to_{b}' for a, b in [
    ('string', 'string'), ('string', 'int64'), ('string', 'decimal'),
    ('string', 'boolean'), ('string', 'date'), ('string', 'datetime'),
    ('int64', 'string'), ('int64', 'int64'), ('int64', 'decimal'),
    ('decimal', 'string'), ('decimal', 'int64'), ('decimal', 'decimal'),
    ('boolean', 'string'), ('boolean', 'boolean'),
    ('date', 'string'), ('date', 'date'), ('date', 'datetime'),
    ('datetime', 'string'), ('datetime', 'date'), ('datetime', 'datetime'),
]]
positive = [
    '1', 'abc', '-42', '123456789012345678901234567890123456.78',
    'true', '2024-02-29', '2026-10-30T12:00:00+08:00',
    '9223372036854775807', '-9223372036854775808', '42.00',
    '123.40', '42', '10.3', 'false', 'true',
    '2024-02-29', '2026-10-30', '2026-10-30T00:00:00+08:00',
    '2026-10-30T23:30:00-04:00', '2026-10-30', '2026-10-31T11:30:00+08:00',
]
if case == 'half_even':
    positive[header.index('decimal_to_decimal')] = '10.2'
expected = [header, positive, ['2'] + ['__P3_NULL__'] * 20]
if rows != expected:
    raise SystemExit(f'CAST matrix output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 2, 'output_rows': 2,
                  'conversions': 20, 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
