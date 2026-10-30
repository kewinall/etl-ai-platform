"""Run pinned synthetic Hop probes with no network or database metadata."""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

fmt = sys.argv[1]
mode = sys.argv[2] if len(sys.argv) > 2 else 'source'
dataset = sys.argv[3] if len(sys.argv) > 3 else 'customer'
if fmt not in {'csv', 'xlsx'} or mode not in {'source', 'select'}:
    raise SystemExit('unsupported probe')
if dataset not in {'customer', 'semantics', 'semantics_bad'}:
    raise SystemExit('unsupported synthetic dataset')
if dataset != 'customer' and (fmt != 'csv' or mode != 'select'):
    raise SystemExit('semantic dataset supports CSV SELECT only')
fixture = Path(f'/fixtures/{dataset}.{fmt}')
expected_hash = {
    'customer.csv': '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    'customer.xlsx': '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
    'semantics.csv': 'd67a53da095c4bfe9ee8b3ac22d417368061e65fb84fa927f3ceaeeff650a5e2',
    'semantics_bad.csv': 'f80a4568baf0fce537d96edcc0e91857e2c9a318f219e09422483c020c7547ff',
}[fixture.name]
if hashlib.sha256(fixture.read_bytes()).hexdigest() != expected_hash:
    raise SystemExit('synthetic fixture digest mismatch')
config = Path('/tmp/hop-config')
config.mkdir(mode=0o700)
(config / 'hop-config.json').write_text(json.dumps({'variables': [
    {'name': 'HOP_EMPTY_STRING_DIFFERS_FROM_NULL', 'value': 'Y'},
    {'name': 'HOP_AGGREGATION_ALL_NULLS_ARE_ZERO', 'value': 'N'},
    {'name': 'HOP_AGGREGATION_MIN_NULL_IS_VALUED', 'value': 'N'},
]}))
metadata = Path('/tmp/metadata.json')
local = json.loads(Path('/fixtures/metadata/local.json').read_text())
metadata.write_text(json.dumps({'pipeline-run-configuration': [local]}))
os.environ['HOP_CONFIG_FOLDER'] = str(config)
os.environ['HOP_PLUGIN_BASE_FOLDERS'] = '/opt/hop/plugins'
probe_name = (f'customer_{fmt}' if mode == 'source' else
              f'select_{"semantics" if dataset != "customer" else fmt}')
command = [
    'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
    '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
    '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
    '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
    'org.apache.hop.run.HopRun', f'--file=/probes/{probe_name}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture}' +
    (f',OUTPUT_BASE=/results/{probe_name}' if mode == 'select' else ''),
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if dataset == 'semantics_bad':
    if result.returncode == 0 or 'SOURCE_REJECT row=1' not in result.stdout:
        print(result.stdout, file=sys.stderr)
        raise SystemExit('unknown escape was not rejected by Hop')
    print(json.dumps({'dataset': dataset, 'hop_exit_code': result.returncode,
                      'rejected': True, 'network': 'none', 'status': 'PASS'}))
    raise SystemExit(0)
expected_count = 9 if dataset == 'semantics' else 5
if result.returncode or counts != [str(expected_count)]:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'Hop {dataset} {fmt} source gate failed: exit={result.returncode}, rows={counts}')
if mode == 'select':
    with Path(f'/results/{probe_name}.csv').open(encoding='utf-8', newline='') as stream:
        output_rows = list(csv.reader(stream))
    if dataset == 'customer':
        expected_rows = [['area', 'customer_id'], ['北區', 'C001'],
                         ['北區', '__P3_NULL__'], ['南區', 'C003'],
                         ['南區', 'C004'], ['北區', 'C005']]
    else:
        expected_rows = [['id', 'text'], ['1', '__P3_NULL__'], ['2', ''],
                         ['3', ' '], ['4', 'NULL'], ['5', 'A'], ['6', r'\N'],
                         ['7', 'a,"b\nc'], ['8', '😀'], ['9', '\ue000']]
    if output_rows != expected_rows:
        raise SystemExit(f'Hop {dataset} {fmt} output mismatch: {output_rows!r}')
print(json.dumps({'dataset': dataset, 'format': fmt, 'mode': mode,
                  'hop_exit_code': result.returncode, 'source_rows': int(counts[0]),
                  'expected_rows': expected_count, 'network': 'none',
                  'database_metadata': False, 'status': 'PASS'}))
