"""Host-side P4 Hop sandbox probe and process ledger; no product execution API.

This operator tool does not mount a Docker socket into platform services. It
does not accept user HPL, source bytes, credentials or a database network.
"""
import argparse
import fcntl
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from uuid import UUID

IMAGE = 'ais-etl-worker:dev'
IMAGE_ID = 'sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4'
MEMORY_BYTES = 1024**3
ROOT = Path(__file__).resolve().parents[1] / '.state' / 'hop-sandbox'
HOP_SAMPLE = '/opt/hop/config/projects/samples/transforms/delay-row-basic.hpl'
HOP_SAMPLE_SHA256 = '874c35f4c7b55f291c535c0cfc70da8477a8015c5606c158c835de9bb577d939'


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def identity(value):
    return str(UUID(value))


def container_name(run_id):
    return 'etl-ai-p4-hop-' + UUID(run_id).hex


def private_json(path, body):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix('.tmp')
    if temporary.exists():
        raise RuntimeError('previous ledger write needs reconciliation')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as output:
        json.dump(body, output, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def launch_lock():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(ROOT, 0o700)
    descriptor = os.open(ROOT / '.launch.lock',
                         os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def serialized_launch(function):
    @wraps(function)
    def wrapped(*args):
        with launch_lock():
            return function(*args)
    return wrapped


def load(run_id):
    path = ROOT / (UUID(run_id).hex + '.json')
    if not path.is_file():
        raise RuntimeError('unknown sandbox run')
    return json.loads(path.read_text())


def resource_gate():
    available = next(int(line.split()[1]) * 1024 for line in
                     Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    active = run('docker', 'ps', '-q', '--filter', 'label=etl.ai.p4.sandbox=true').splitlines()
    if available - (len(active) + 1) * MEMORY_BYTES < 3 * 1024**3:
        raise RuntimeError('projected memory headroom below 3 GiB')
    if shutil.disk_usage(ROOT.parents[1]).free < 20 * 1024**3:
        raise RuntimeError('disk headroom below 20 GiB')


def inspect_container(record):
    item = json.loads(run('docker', 'inspect', record['container_id']))[0]
    config, host = item['Config'], item['HostConfig']
    expected = {
        'etl.ai.p4.sandbox': 'true',
        'etl.ai.project': record['project_id'],
        'etl.ai.run': record['run_id'],
    }
    if record.get('probe_kind') == 'hop':
        expected['etl.ai.p4.kind'] = 'hop'
    if (item['Id'] != record['container_id'] or item['Image'] != IMAGE_ID
            or config['User'] != '10001:10001'
            or any(config['Labels'].get(key) != value for key, value in expected.items())
            or host['NetworkMode'] != 'none'
            or host['Memory'] != MEMORY_BYTES or host['NanoCpus'] != 10**9
            or host['PidsLimit'] != 128 or host['ReadonlyRootfs'] is not True
            or host['CapDrop'] != ['ALL']
            or host['SecurityOpt'] != ['no-new-privileges:true']
            or item['Mounts']):
        raise RuntimeError('sandbox isolation contract changed')
    if set(host['Tmpfs']) != {'/work', '/tmp'}:
        raise RuntimeError('sandbox tmpfs contract changed')
    return {'container_id': item['Id'], 'image_id': item['Image'],
            'project_id': record['project_id'], 'run_id': record['run_id'],
            'state': item['State']['Status'], 'host_pid': item['State']['Pid'],
            'started_at': item['State']['StartedAt'],
            'finished_at': item['State']['FinishedAt'],
            'exit_code': item['State']['ExitCode'],
            'network': host['NetworkMode'], 'user': config['User'],
            'memory_bytes': host['Memory'], 'cpus': host['NanoCpus'] / 10**9,
            'pids_limit': host['PidsLimit'], 'readonly': host['ReadonlyRootfs'],
            'mount_count': len(item['Mounts'])}


@serialized_launch
def launch(project_id, run_id, seconds):
    project_id, run_id = identity(project_id), identity(run_id)
    if not 10 <= seconds <= 300:
        raise RuntimeError('probe duration must be 10–300 seconds')
    if run('docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}') != IMAGE_ID:
        raise RuntimeError('fixed P0 Hop 2.12 image digest mismatch')
    resource_gate()
    if (ROOT / (UUID(run_id).hex + '.json')).exists():
        raise RuntimeError('run identity already used')
    name = container_name(run_id)
    code = 'import pathlib,time; pathlib.Path("/work").mkdir(exist_ok=True); time.sleep(' + str(seconds) + ')'
    container_id = run(
        'docker', 'run', '-d', '--pull=never', '--name', name,
        '--label', 'etl.ai.p4.sandbox=true',
        '--label', 'etl.ai.project=' + project_id,
        '--label', 'etl.ai.run=' + run_id,
        '--network', 'none', '--read-only', '--memory', '1g', '--memory-swap', '1g',
        '--cpus', '1', '--pids-limit', '128', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true', '--user', '10001:10001',
        '--tmpfs', '/work:rw,nosuid,nodev,size=256m,uid=10001,gid=10001,mode=0700',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
        '--workdir', '/work', '--entrypoint', 'python3', IMAGE_ID,
        '-c', code)
    record = {'project_id': project_id, 'run_id': run_id,
              'container_id': container_id, 'image_id': IMAGE_ID,
              'created_at': datetime.now(UTC).isoformat(),
              'probe_only': True, 'execution_ready': False}
    private_json(ROOT / (UUID(run_id).hex + '.json'), record)
    return inspect_container(record)


@serialized_launch
def launch_hop(project_id, run_id):
    """Run only the pinned, non-writing bundled sample as container PID 1."""
    project_id, run_id = identity(project_id), identity(run_id)
    if run('docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}') != IMAGE_ID:
        raise RuntimeError('fixed P0 Hop 2.12 image digest mismatch')
    resource_gate()
    if run('docker', 'ps', '-q', '--filter', 'label=etl.ai.p4.kind=hop').split():
        raise RuntimeError('another Hop probe is active')
    sample_digest = run('docker', 'run', '--rm', '--pull=never', '--network', 'none',
                        '--read-only', '--cap-drop', 'ALL', '--security-opt',
                        'no-new-privileges:true', '--entrypoint', 'sha256sum',
                        IMAGE_ID, HOP_SAMPLE).split()[0]
    if sample_digest != HOP_SAMPLE_SHA256:
        raise RuntimeError('fixed Hop sample bytes changed')
    if (ROOT / (UUID(run_id).hex + '.json')).exists():
        raise RuntimeError('run identity already used')
    metadata = {'pipeline-run-configuration': [{
        'engineRunConfiguration': {'Local': {
            'feedback_size': '50000', 'sample_size': '100',
            'sample_type_in_gui': 'Last', 'rowset_size': '10000',
            'safe_mode': False, 'show_feedback': False,
            'topo_sort': False, 'gather_metrics': False}},
        'name': 'local', 'configurationVariables': [],
        'description': '', 'defaultSelection': True}]}
    java = [
        'java', '-Xmx512m', '-DHOP_CONFIG_FOLDER=/tmp',
        '-DHOP_PLUGIN_BASE_FOLDERS=/opt/hop/plugins',
        '-DHOP_PLATFORM_RUNTIME=Run', '-DHOP_AUTO_CREATE_CONFIG=Y',
        '-cp', '/opt/hop/lib/core/*:/opt/hop/lib/beam/*:/opt/hop/lib/swt/linux/x86_64/*',
        'org.apache.hop.run.HopRun', f'--file={HOP_SAMPLE}',
        '--metadata-export=/tmp/metadata.json', '--runconfig=local', '--level=BASIC',
    ]
    bootstrap = ('import os,pathlib; '
                 'pathlib.Path("/tmp/metadata.json").write_text('
                 + repr(json.dumps(metadata)) + '); '
                 'os.execvp("java", ' + repr(java) + ')')
    container_id = run(
        'docker', 'run', '-d', '--pull=never', '--name', container_name(run_id),
        '--label', 'etl.ai.p4.sandbox=true',
        '--label', 'etl.ai.p4.kind=hop',
        '--label', 'etl.ai.project=' + project_id,
        '--label', 'etl.ai.run=' + run_id,
        '--network', 'none', '--read-only', '--memory', '1g', '--memory-swap', '1g',
        '--cpus', '1', '--pids-limit', '128', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true', '--user', '10001:10001',
        '--tmpfs', '/work:rw,nosuid,nodev,size=256m,uid=10001,gid=10001,mode=0700',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
        '--workdir', '/work', '--entrypoint', 'python3', IMAGE_ID,
        '-c', bootstrap)
    record = {'project_id': project_id, 'run_id': run_id,
              'container_id': container_id, 'image_id': IMAGE_ID,
              'created_at': datetime.now(UTC).isoformat(),
              'probe_kind': 'hop', 'sample_sha256': HOP_SAMPLE_SHA256,
              'probe_only': True, 'execution_ready': False}
    private_json(ROOT / (UUID(run_id).hex + '.json'), record)
    return inspect_container(record)


def observe(run_id, lease_seconds):
    record = load(identity(run_id))
    item = inspect_container(record)
    elapsed = (datetime.now(UTC)
               - datetime.fromisoformat(record['created_at'])).total_seconds()
    item['lease_expired'] = elapsed >= lease_seconds
    item['reconciliation_required'] = item['lease_expired'] and item['state'] == 'running'
    item['probe_only'] = True
    item['execution_ready'] = False
    return item


def stop(run_id, reason):
    if not reason.strip() or len(reason) > 200:
        raise RuntimeError('explicit stop reason required')
    record = load(identity(run_id))
    before = inspect_container(record)
    if before['state'] == 'running':
        run('docker', 'stop', '--time', '10', record['container_id'])
    after = inspect_container(record)
    private_json(ROOT / (UUID(run_id).hex + '.json'),
                 {**record, 'stopped_at': datetime.now(UTC).isoformat(),
                  'stop_reason': reason, 'last_state': after['state']})
    return after


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    start = sub.add_parser('launch-probe')
    start.add_argument('--project', required=True)
    start.add_argument('--run', required=True)
    start.add_argument('--seconds', type=int, default=120)
    hop = sub.add_parser('launch-hop-probe')
    hop.add_argument('--project', required=True)
    hop.add_argument('--run', required=True)
    state = sub.add_parser('observe')
    state.add_argument('--run', required=True)
    state.add_argument('--lease-seconds', type=int, default=60)
    ending = sub.add_parser('stop')
    ending.add_argument('--run', required=True)
    ending.add_argument('--reason', required=True)
    args = parser.parse_args()
    if args.action == 'launch-probe':
        result = launch(args.project, args.run, args.seconds)
    elif args.action == 'launch-hop-probe':
        result = launch_hop(args.project, args.run)
    elif args.action == 'observe':
        result = observe(args.run, args.lease_seconds)
    else:
        result = stop(args.run, args.reason)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
