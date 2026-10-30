"""Execute one fixed synthetic aggregate probe in isolated Hop 2.12."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

name = sys.argv[1]
if name not in {'grouped', 'empty_ungrouped', 'empty_grouped',
                'all_null_group', 'overflow'}:
    raise SystemExit('unknown aggregate probe')
manifest = json.loads(Path(f'/probes/{name}.json').read_text())
body = {key: value for key, value in manifest.items() if key != 'manifest_digest'}
encoded = json.dumps(body, sort_keys=True, separators=(',', ':'),
                     ensure_ascii=False, allow_nan=False).encode()
if hashlib.sha256(encoded).hexdigest() != manifest['manifest_digest']:
    raise SystemExit('aggregate manifest changed')
hpl = Path(f'/probes/{name}.hpl')
source = Path(f'/probes/{name}.source')
if (hashlib.sha256(hpl.read_bytes()).hexdigest() != manifest['hpl_sha256']
        or hashlib.sha256(source.read_bytes()).hexdigest() != manifest['source_sha256']):
    raise SystemExit('aggregate HPL/source changed')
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
if name == 'overflow':
    if (result.returncode == 0 or 'AGG_DECIMAL_OVERFLOW field_index=3' not in result.stdout
            or 'Validate aggregate capacity.0 - Finished processing' not in result.stdout):
        print(result.stdout, file=sys.stderr)
        raise SystemExit('aggregate precision overflow was not rejected')
    print(json.dumps({'case': name, 'rejected': 'AGG_DECIMAL_OVERFLOW',
                      'hop_exit_code': result.returncode, 'status': 'PASS'}))
    raise SystemExit(0)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != [str(manifest['source_row_count'])]:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{name} Hop failed: exit={result.returncode}, source={counts}')
output = Path(f'/results/{name}.csv')
if output.exists():
    with output.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.reader(stream))
else:
    rows = []
if name == 'grouped':
    expected = [
        ['group_id', 'n_rows', 'n_tags', 'amount_sum', 'amount_min', 'amount_max'],
        ['A', '2', '1', '3.75', '1.25', '2.50'],
        ['B', '2', '2', '3.75', '3.75', '3.75'],
    ]
elif name == 'all_null_group':
    expected = [
        ['group_id', 'n_rows', 'n_tags', 'amount_sum', 'amount_min', 'amount_max'],
        ['C', '2', '0', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__'],
    ]
elif name == 'empty_grouped':
    expected = []
else:
    expected = [
        ['n_rows', 'n_tags', 'amount_sum', 'amount_min', 'amount_max'],
        ['0', '0', '__P3_NULL__', '__P3_NULL__', '__P3_NULL__'],
    ]
if rows != expected:
    raise SystemExit(f'{name} P2 oracle mismatch: {rows!r}')
print(json.dumps({'case': name, 'source_rows': manifest['source_row_count'],
                  'output_rows': max(0, len(rows) - 1), 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
