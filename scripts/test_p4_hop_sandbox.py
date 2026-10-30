"""Real Docker isolation and lease-fencing probe for the fixed P0 Hop image."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import hop_sandbox
from hop_sandbox import IMAGE_ID, launch, observe, stop


def command(*args):
    return subprocess.run(args, text=True, capture_output=True, check=False)


def main():
    project_a, project_b, run_a, run_b = [str(uuid4()) for _ in range(4)]
    records = []
    passed = False
    try:
        with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as checkout:
            original_root = hop_sandbox.ROOT
            try:
                hop_sandbox.ROOT = Path(checkout) / '.state' / 'hop-sandbox'
                hop_sandbox.resource_gate()
                assert not hop_sandbox.ROOT.parent.exists()
            finally:
                hop_sandbox.ROOT = original_root
        for project, run_id in ((project_a, run_a), (project_b, run_b)):
            row = launch(project, run_id, 120)
            records.append(row)
            assert row['state'] == 'running' and row['host_pid'] > 0
            assert row['image_id'] == IMAGE_ID
            assert row['user'] == '10001:10001'
            assert row['network'] == 'none'
            assert row['memory_bytes'] == 1024**3 and row['cpus'] == 1
            assert row['pids_limit'] == 128 and row['readonly']
            assert row['mount_count'] == 0
        first, second = [row['container_id'] for row in records]
        assert command('docker', 'exec', '-u', '10001:10001', first,
                       'sh', '-c', 'printf first > /work/project-marker').returncode == 0
        assert command('docker', 'exec', '-u', '10001:10001', second,
                       'sh', '-c', 'test ! -e /work/project-marker').returncode == 0
        assert command('docker', 'exec', '-u', '10001:10001', second,
                       'sh', '-c', 'printf second > /work/project-marker').returncode == 0
        assert command('docker', 'exec', '-u', '10001:10001', first,
                       'sh', '-c', 'test "$(cat /work/project-marker)" = first').returncode == 0
        for row in records:
            cid = row['container_id']
            assert command('docker', 'exec', cid, 'sh', '-c',
                           'test ! -e /run/secrets && test -d /opt/hop/lib').returncode == 0
            state = observe(row['run_id'], 0)
            assert state['lease_expired'] and state['reconciliation_required']
            assert state['state'] == 'running' and state['host_pid'] == row['host_pid']
            assert state['execution_ready'] is False
        for row in records:
            ended = stop(row['run_id'], 'P4-01 synthetic isolation probe complete')
            assert ended['state'] == 'exited' and ended['host_pid'] == 0
        passed = True
        print(json.dumps({'image_id': IMAGE_ID, 'projects': 2, 'runs': 2,
                          'uid': '10001:10001', 'network': 'none',
                          'cpu_each': 1, 'memory_bytes_each': 1024**3,
                          'isolated_tmpfs': True, 'credentials_mounted': False,
                          'lease_expiry_killed_process': False,
                          'explicit_stop_confirmed': True, 'status': 'PASS'}))
    finally:
        if passed:
            for row in records:
                command('docker', 'rm', row['container_id'])
        else:
            print(json.dumps({'status': 'FAILED', 'container_ids': [
                row['container_id'] for row in records],
                'scene_preserved': True}))


if __name__ == '__main__':
    main()
