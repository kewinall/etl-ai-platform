"""Run one verified Run-bound Hop staging attempt in an isolated container.

The host has already fenced the lease and checked the DB-reserved digest.
This process rechecks the transferred bytes; it has no final-table privilege.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from p4_bound_bundle import RUNTIME_STAGING_SCHEMA, STAGING_SCHEMA, read_directory


def _local_configuration():
    return {'name': 'local', 'configurationVariables': [], 'description': '',
            'defaultSelection': True, 'engineRunConfiguration': {'Local': {
                'feedback_size': '50000', 'sample_size': '100',
                'sample_type_in_gui': 'Last', 'rowset_size': '10000',
                'safe_mode': False, 'show_feedback': False, 'topo_sort': False,
                'gather_metrics': False}}}


def _count(logs, transform):
    expression = (re.escape(transform) + r'\.0 - Finished processing '
                  r'\(I=\d+, O=\d+, R=\d+, W=(\d+),')
    values = re.findall(expression, logs)
    if len(values) != 1:
        raise RuntimeError('Hop row-count evidence missing')
    return int(values[0])


def run(bundle: Path, scope: dict, password: str):
    envelope = read_directory(bundle, **scope)
    if not 1 <= len(password) <= 128 or '\n' in password or '\r' in password:
        raise RuntimeError('runner credential invalid')
    manifest = envelope['manifest']
    sources = envelope['source_files']
    if len(sources) == 1:
        parameters = {'SOURCE_FILE': bundle / sources[0]['name']}
        read_steps = ['Read source']
    else:
        parameters = {'LEFT_SOURCE_FILE': bundle / sources[0]['name'],
                      'RIGHT_SOURCE_FILE': bundle / sources[1]['name']}
        read_steps = ['Read left source', 'Read right source']
    config = Path('/tmp/hop-config')
    config.mkdir(mode=0o700)
    (config / 'hop-config.json').write_text(json.dumps({'variables': [
        {'name': 'HOP_EMPTY_STRING_DIFFERS_FROM_NULL', 'value': 'Y'},
        {'name': 'HOP_AGGREGATION_ALL_NULLS_ARE_ZERO', 'value': 'N'},
        {'name': 'HOP_AGGREGATION_MIN_NULL_IS_VALUED', 'value': 'N'},
    ]}))
    runner_user = ('etl_ai_trial_runner' if scope.get('staging_schema', STAGING_SCHEMA)
                   == RUNTIME_STAGING_SCHEMA else 'etl_ai_p0_runner')
    metadata = {'pipeline-run-configuration': [_local_configuration()], 'rdbms': [{
        'name': 'p4_staging', 'rdbms': {'VERTICA5': {
            'databaseName': 'AIServer', 'pluginId': 'VERTICA5',
            'pluginName': 'Vertica 5', 'accessType': 0,
            'hostname': 'vertica-lab', 'port': '5433',
            'username': runner_user, 'password': password,
            'attributes': {'EXTRA_OPTION_VERTICA5.TLSmode': 'disable'},
        }}}]}
    target = Path('/tmp/metadata.json')
    target.write_text(json.dumps(metadata))
    target.chmod(0o600)
    os.environ['HOP_CONFIG_FOLDER'] = str(config)
    os.environ['HOP_PLUGIN_BASE_FOLDERS'] = '/opt/hop/plugins'
    command = [
        'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp/hop-config',
        '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
        '-DHOP_SHARED_JDBC_FOLDERS=/opt/hop/lib/jdbc',
        '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
        '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
        'org.apache.hop.run.HopRun', f'--file={bundle / "bound.hpl"}',
        f'--metadata-export={target}', '--runconfig=local', '--level=DETAILED',
        '--parameters=' + ','.join(f'{key}={value}' for key, value in parameters.items()),
    ]
    try:
        result = subprocess.run(command, cwd='/opt/hop', text=True,
                                capture_output=True, timeout=120, check=False)
        logs = (result.stdout + result.stderr).replace(password, '<REDACTED>')
    finally:
        target.unlink(missing_ok=True)
    input_rows = [_count(logs, name) for name in read_steps]
    expected_rows = [item['source_row_count'] for item in manifest['source_bindings']]
    output_rows = _count(logs, 'P3 controlled APPEND draft')
    if result.returncode != 0 or input_rows != expected_rows or output_rows < 0:
        raise RuntimeError('Hop staging row-count or execution gate failed')
    return {'status': 'HOP_STAGING_COMPLETED', 'run_id': scope['run_id'],
            'task_id': scope['task_id'], 'epoch': scope['epoch'],
            'input_rows': input_rows, 'hop_output_rows': output_rows,
            'staging_table': manifest['staging_table'],
            'independent_verification': 'PENDING', 'final_write': False}


def main():
    parser = argparse.ArgumentParser(description='Run one verified P4 staging HPL')
    for name in ('run-id', 'task-id', 'epoch', 'staging-manifest-digest',
                 'bound-hpl-sha256'):
        parser.add_argument('--' + name, required=True,
                            type=int if name == 'epoch' else str)
    parser.add_argument('--staging-schema', choices=(STAGING_SCHEMA,
                                                     RUNTIME_STAGING_SCHEMA),
                        default=STAGING_SCHEMA)
    args = parser.parse_args()
    scope = {'run_id': args.run_id, 'task_id': args.task_id, 'epoch': args.epoch,
             'staging_manifest_digest': args.staging_manifest_digest,
             'bound_hpl_sha256': args.bound_hpl_sha256,
             'staging_schema': args.staging_schema}
    password = sys.stdin.readline(129).rstrip('\n')
    print(json.dumps(run(Path('/bundle'), scope, password), sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError,
            subprocess.SubprocessError) as error:
        print('P4 bound staging refused: ' + str(error).splitlines()[0][:160],
              file=sys.stderr)
        raise SystemExit(1) from None
