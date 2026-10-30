"""Run pinned six-type source probe with fixed synthetic expectations."""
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
    'positive_csv': ('typed_mixed.csv', None),
    'positive_xlsx': ('typed_mixed.xlsx', None),
    'boolean_invalid': ('typed_boolean_invalid.csv', 'SOURCE_BOOLEAN_INVALID row=1'),
    'date_invalid': ('typed_date_invalid.csv', 'SOURCE_DATE_INVALID row=1'),
    'datetime_ambiguous': ('typed_datetime_ambiguous.csv', 'SOURCE_DATETIME_INVALID row=1'),
    'datetime_gap': ('typed_datetime_gap.csv', 'SOURCE_DATETIME_INVALID row=1'),
    'datetime_offset': ('typed_datetime_offset.csv', 'SOURCE_DATETIME_INVALID row=1'),
    'escape_invalid': ('typed_escape_invalid.csv', 'SOURCE_ESCAPE_INVALID row=1'),
    'decimal_rounding': ('typed_decimal_rounding.csv', 'SOURCE_DECIMAL_ROUNDING_REQUIRED row=1'),
    'integer_overflow': ('typed_integer_overflow.csv', 'SOURCE_INTEGER_OVERFLOW row=1'),
    'decimal_overflow': ('typed_decimal_overflow.csv', 'SOURCE_DECIMAL_OVERFLOW row=1'),
    'null_required': ('typed_null_required.csv', 'SOURCE_NULL_NOT_ALLOWED row=1'),
    'length': ('typed_length.csv', 'SOURCE_LENGTH_EXCEEDED row=1'),
}
hashes = {
    'typed_mixed.csv': 'f3c4ee3e210ec45c85315b18091e6fbc89662c13ee3db584120a9c81ab20cb7c',
    'typed_mixed.xlsx': '64fc215d96c720c479d7184402937d15ac56485d9fd2f217d4009697e7b2c72d',
    'typed_boolean_invalid.csv': '727984f2586a55d2b1a2049efbe2b77056d914220866710ebfe7f4304bf3a184',
    'typed_date_invalid.csv': '39c970fdb3fea436f11c41f0da8596b181b52674eb4c108c0a8a7f11df185161',
    'typed_datetime_ambiguous.csv': 'e3d110bed156417a8fe7e78dc5dd1f0e23ad916f14078d72165e173d88f29ef6',
    'typed_datetime_gap.csv': '1c2a23a2079ffb66d68e4dadb700932001b4b6f955bbd7976b42243b2871a2ba',
    'typed_datetime_offset.csv': 'b32ed9446c72e146626bec71befc40c629c3aee22dbf2be10168fa6139f2edf2',
    'typed_escape_invalid.csv': '8391d5110629f56070138fbe57a861279ae0c9958e8c72e70d815522aa82a9ee',
    'typed_decimal_rounding.csv': 'b420baf8e50ce6f731008234e26e428ee0192a583438615de5b6ccb2b20213ec',
    'typed_integer_overflow.csv': '77adf47936f1cf07d6f1ddf2f5e7b16d1fe4e81a8c378a4bdcb54da324521039',
    'typed_decimal_overflow.csv': '38a96f4155dd82dcd0a16c9a7d40faf062fc75b1c7aae45385d6520a6bf3503a',
    'typed_null_required.csv': '2a461754c9a19d4b1d9feab942d1466f77a06b01822a4b58d46c3e26edbeb797',
    'typed_length.csv': '4c875cdbff128a0329d43803b70bc1952ad51de11b5a2f0c65530638524abc9d',
}
if case not in cases:
    raise SystemExit('unknown typed source case')
filename, expected_error = cases[case]
fixture = Path('/fixtures') / filename
if hashlib.sha256(fixture.read_bytes()).hexdigest() != hashes[filename]:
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
    'org.apache.hop.run.HopRun', f'--file=/probes/typed_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/typed_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
if expected_error:
    if result.returncode == 0 or expected_error not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'Typed source {case} did not reject as specified')
    print(json.dumps({'case': case, 'rejected': expected_error,
                      'hop_exit_code': result.returncode, 'network': 'none', 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['4']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'Typed source {case} Hop failed: exit={result.returncode}, source={counts}')
with Path(f'/results/typed_{case}.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
expected = [
    ['row_id', 'n', 'amount', 'flag', 'day', 'event_time', 'memo'],
    ['1', '9223372036854775807', '123456789012345678901234567890123456.78',
     'true', '2024-02-29', '2026-10-29T08:00:00+08:00', r'\N'],
    ['2', '-9223372036854775808', '0.00', 'false', '2026-10-30',
     '2026-10-29T08:00:00+08:00', ''],
    ['3', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__',
     '__P3_NULL__', '__P3_NULL__'],
    ['4', '2', '10.25', 'true', '2026-01-01',
     '2026-10-29T08:00:00.123456+08:00', '北區'],
]
if rows != expected:
    raise SystemExit(f'Typed source {case} output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 4, 'output_rows': 4,
                  'types': ['STRING','INT64','DECIMAL','BOOLEAN','DATE','DATETIME'],
                  'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
