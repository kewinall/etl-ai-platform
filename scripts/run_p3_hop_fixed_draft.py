"""Native Hop loads a fixed draft, but its unbound TableOutput blocks execution."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

case = sys.argv[1]
if case not in {'aggregate', 'dedup', 'join'}:
    raise SystemExit('unknown fixed draft case')
manifest = json.loads(Path(f'/drafts/{case}.json').read_text())
body = {key: value for key, value in manifest.items() if key != 'manifest_digest'}
encoded = json.dumps(body, sort_keys=True, separators=(',', ':'),
                     ensure_ascii=False, allow_nan=False).encode()
hpl = Path(f'/drafts/{case}.hpl')
if (hashlib.sha256(encoded).hexdigest() != manifest['manifest_digest']
        or hashlib.sha256(hpl.read_bytes()).hexdigest() != manifest['hpl_sha256']
        or manifest['execution_ready'] is not False
        or manifest['connection_binding'] != 'UNBOUND'
        or manifest['batch_binding'] != 'UNBOUND'):
    raise SystemExit('fixed draft bytes or binding changed')
names = ('customers', 'regions') if case == 'join' else ('input',)
parameters = []
for index, name in enumerate(names):
    source = Path(f'/drafts/{case}.{name}.source')
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['source_bindings'][index]['source_sha256']:
        raise SystemExit('fixed source bytes changed')
    key = ('LEFT_SOURCE_FILE', 'RIGHT_SOURCE_FILE')[index] if case == 'join' else 'SOURCE_FILE'
    parameters.append(f'{key}={source}')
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
    'org.apache.hop.run.HopRun', f'--file=/drafts/{case}.hpl',
    f'--metadata-export={metadata}', '--runconfig=local', '--level=DETAILED',
    f'--parameters={",".join(parameters)}',
]
result = subprocess.run(command, cwd='/opt/hop', stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, timeout=90, check=False)
if (result.returncode == 0
        or 'P3 controlled APPEND draft.0 - ERROR: Error initializing transform' not in result.stdout
        or 'TableOutput.init' not in result.stdout
        or 'We failed to initialize at least one transform.  Execution can not begin!' not in result.stdout
        or 'Finished processing' in result.stdout):
    print(result.stdout, file=sys.stderr)
    raise SystemExit(f'{case} did not fail closed after native Hop load')
print(json.dumps({'case': case, 'native_hop_loaded': True,
                  'table_output_connection': 'UNBOUND', 'execution_started': False,
                  'database_metadata': False, 'network': 'none', 'status': 'PASS'}))
