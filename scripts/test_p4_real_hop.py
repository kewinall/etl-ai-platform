"""Two-project, real Java HopRun probe with no database or external sink."""
import json
import subprocess
import time
from uuid import uuid4

from hop_sandbox import HOP_SAMPLE_SHA256, IMAGE_ID, launch_hop, observe, stop


def command(*args):
    return subprocess.run(args, text=True, capture_output=True, check=False)


def running_hop(container_id):
    top = command('docker', 'top', container_id)
    logs = command('docker', 'logs', container_id)
    return (top.returncode == 0 and logs.returncode == 0
            and 'org.apache.hop.run.HopRun' in top.stdout
            and 'Execution started for pipeline [delay-row-basic]' in logs.stdout + logs.stderr)


def main():
    project_a, project_b, run_a, run_b = [str(uuid4()) for _ in range(4)]
    rows = []
    passed = False
    try:
        for index, (project, run_id) in enumerate(((project_a, run_a), (project_b, run_b))):
            row = launch_hop(project, run_id)
            rows.append(row)
            cid = row['container_id']
            assert row['image_id'] == IMAGE_ID
            assert row['network'] == 'none' and row['user'] == '10001:10001'
            assert row['readonly'] and row['mount_count'] == 0
            assert row['memory_bytes'] == 1024**3 and row['cpus'] == 1
            assert row['pids_limit'] == 128
            for _ in range(50):
                if running_hop(cid):
                    break
                state = observe(run_id, 60)
                if state['state'] != 'running':
                    raise RuntimeError('Hop ended before the probe observed execution')
                time.sleep(0.2)
            else:
                raise RuntimeError('Hop process did not reach pipeline execution')
            state = observe(run_id, 0)
            assert state['state'] == 'running' and state['host_pid'] == row['host_pid']
            assert state['lease_expired'] and state['reconciliation_required']
            assert state['execution_ready'] is False
            if index == 1:
                assert command('docker', 'exec', cid, 'sh', '-c',
                               'test ! -e /work/project-marker').returncode == 0
            marker = f'project-{index}'
            assert command('docker', 'exec', cid, 'sh', '-c',
                           f'printf {marker} > /work/project-marker').returncode == 0
            if index == 0:
                try:
                    launch_hop(project_b, run_b)
                except RuntimeError as error:
                    assert str(error) == 'another Hop probe is active'
                else:
                    raise AssertionError('second global Hop process was allowed')
            else:
                assert command('docker', 'exec', cid, 'sh', '-c',
                               'test "$(cat /work/project-marker)" = project-1').returncode == 0
            ended = stop(run_id, 'P4-01b synthetic Hop execution observed')
            assert ended['state'] == 'exited' and ended['host_pid'] == 0
        passed = True
        print(json.dumps({'status': 'PASS', 'projects': 2, 'hop_processes': 2,
                          'sample_sha256': HOP_SAMPLE_SHA256, 'global_hop_limit': 1,
                          'network': 'none', 'database_connection': False,
                          'target_write': False, 'lease_expiry_killed_process': False,
                          'explicit_stop_confirmed': True}))
    finally:
        if passed:
            for row in rows:
                command('docker', 'rm', row['container_id'])
        else:
            print(json.dumps({'status': 'FAILED', 'container_ids': [
                row['container_id'] for row in rows], 'scene_preserved': True}))


if __name__ == '__main__':
    main()
