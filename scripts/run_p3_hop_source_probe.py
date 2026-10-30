"""Run one pinned synthetic Hop source probe without network or DB metadata."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

fmt = sys.argv[1]
if fmt not in {'csv', 'xlsx'}:
    raise SystemExit('unsupported probe format')
fixture = Path(f'/fixtures/customer.{fmt}')
expected = {
    'csv': '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    'xlsx': '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
}[fmt]
if hashlib.sha256(fixture.read_bytes()).hexdigest() != expected:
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
command = [
    'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
    '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
    '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
    '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
    'org.apache.hop.run.HopRun', f'--file=/probes/customer_{fmt}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters=SOURCE_FILE={fixture}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
counts = re.findall(r'Read source\.0 - Finished processing \(I=\d+, O=\d+, R=\d+, W=(\d+),',
                    result.stdout)
if result.returncode or counts != ['5']:
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'Hop {fmt} source row gate failed: exit={result.returncode}, rows={counts}')
print(json.dumps({'format': fmt, 'hop_exit_code': result.returncode,
                  'source_rows': int(counts[0]), 'expected_rows': 5,
                  'network': 'none', 'database_metadata': False, 'status': 'PASS'}))
