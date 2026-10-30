"""Run a source-bound composed Hop probe without network or database metadata."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
manifest = json.loads(Path('/probes/manifest.json').read_text())
body = {key: value for key, value in manifest.items() if key != 'manifest_digest'}
encoded = json.dumps(body, sort_keys=True, separators=(',', ':'),
                     ensure_ascii=False, allow_nan=False).encode()
if hashlib.sha256(encoded).hexdigest() != manifest['manifest_digest']:
    raise SystemExit('composed manifest changed')
hpl = Path('/probes/composed.hpl')
source = Path('/probes/composed_source.csv' if case == 'positive'
              else '/fixtures/cast_matrix_integer_overflow.csv')
if hashlib.sha256(hpl.read_bytes()).hexdigest() != manifest['hpl_sha256']:
    raise SystemExit('composed HPL bytes changed')
if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['source_sha256']:
    if case != 'source_mismatch':
        raise SystemExit('unexpected source mismatch')
    print(json.dumps({'case': case, 'rejected': 'SOURCE_DIGEST_MISMATCH',
                      'hop_started': False, 'status': 'PASS'}))
    raise SystemExit(0)
if case != 'positive':
    raise SystemExit('source mismatch was not rejected')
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
    'org.apache.hop.run.HopRun', '--file=/probes/composed.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={source},OUTPUT_BASE=/results/composed',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['3']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'composed Hop failed: exit={result.returncode}, source={counts}')
with Path('/results/composed.csv').open(encoding='utf-8', newline='') as stream:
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
expected = [header, ['2'] + ['__P3_NULL__'] * 20, positive]
if rows != expected:
    raise SystemExit(f'composed P2 oracle output mismatch: {rows!r}')
print(json.dumps({'case': case, 'source_rows': 3, 'output_rows': 2,
                  'sort': 'DESC', 'cast_pairs': 20, 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
