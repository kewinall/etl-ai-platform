"""Execute pinned BOOLEAN/DATE/DATETIME CAST probes under isolated Hop."""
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
    'positive': None,
    'boolean_invalid': 'CAST_BOOLEAN_INVALID row=1',
    'date_invalid': 'CAST_DATE_INVALID row=1',
    'datetime_gap': 'CAST_DATETIME_INVALID row=1',
    'datetime_ambiguous': 'CAST_DATETIME_INVALID row=1',
    'datetime_offset': 'CAST_DATETIME_INVALID row=1',
    'null_required': 'CAST_NULL_NOT_ALLOWED row=1',
}
hashes = {
    'positive': '42554d0df6f571b5b9f409361817abfb1a121b28f9b4e5e0ac8221b1750eccd0',
    'boolean_invalid': '8e10505155e061234260cd309315ae2eefc46f01784a055a4564cbe4e1b301e2',
    'date_invalid': '8681d2ddf0e00be8860838ba8affccff2690e413061cec59fb5db781a7861b30',
    'datetime_gap': '4cb97db0567a8e158c2a99bf6af95e279fc26baf15ba05c3177924fdc1542374',
    'datetime_ambiguous': '1b417c8fc171cdeb45945420b7bf3d5afa1ed76a5017ab39467d390ceaf23f59',
    'datetime_offset': 'ddb30af5919a64624fec514e5015541fdbec977498694c629c72c5ac93ba5262',
    'null_required': '9bb1471e83d8c4712b9f18ba524ff4de53f1f2a80735b465cd804ac69803c525',
}
if case not in cases:
    raise SystemExit('unknown temporal CAST case')
fixture = Path(f'/fixtures/temporal_{case}.csv')
if hashlib.sha256(fixture.read_bytes()).hexdigest() != hashes[case]:
    raise SystemExit(f'{case} fixture digest changed')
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
    'org.apache.hop.run.HopRun', f'--file=/probes/temporal_{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture},OUTPUT_BASE=/results/temporal_{case}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
expected_error = cases[case]
if expected_error:
    if result.returncode == 0 or expected_error not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f'{case} did not reject as specified')
    print(json.dumps({'case': case, 'rejected': expected_error,
                      'hop_exit_code': result.returncode, 'network': 'none', 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['3']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{case} Hop failed: exit={result.returncode}, source={counts}')
with Path('/results/temporal_positive.csv').open(encoding='utf-8', newline='') as stream:
    rows = list(csv.reader(stream))
expected = [
    ['row_id', 'bool_text', 'date_text', 'dt_text', 'date_val', 'dt_val', 'dt_shift', 'flag'],
    ['1', 'true', '2024-02-29', '2026-10-30T12:00:00+08:00',
     '2026-10-30T00:00:00+08:00', '2026-10-30', '2026-10-31T11:30:00+08:00', 'false'],
    ['2', 'false', '2026-10-30', '2026-10-30T12:00:00+08:00',
     '2024-02-29T00:00:00+08:00', '2026-10-30', '2026-10-30T12:30:00+08:00', 'true'],
    ['3', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__',
     '__P3_NULL__', '__P3_NULL__', '__P3_NULL__'],
]
if rows != expected:
    raise SystemExit(f'{case} output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 3, 'output_rows': 3,
                  'conversions': 7, 'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
