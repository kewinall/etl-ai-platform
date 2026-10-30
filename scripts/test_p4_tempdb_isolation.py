"""Synthetic H2 temporary tables in two isolated P4 Hop workspaces."""
import json
import subprocess
from uuid import uuid4

from hop_sandbox import IMAGE_ID, launch, observe, stop

DATABASE_URL = 'jdbc:h2:file:/work/isolated'
H2_JAR = '/opt/hop/lib/jdbc/h2-2.2.224.jar'


def command(*args):
    return subprocess.run(args, text=True, capture_output=True, check=False)


def sql(container_id, statement):
    return command('docker', 'exec', container_id, 'java', '-cp', H2_JAR,
                   'org.h2.tools.Shell', '-url', DATABASE_URL, '-user', 'sa',
                   '-password', '', '-sql', statement)


def main():
    projects = [str(uuid4()), str(uuid4())]
    runs = [str(uuid4()), str(uuid4())]
    rows = []
    passed = False
    try:
        for project, run_id in zip(projects, runs, strict=True):
            row = launch(project, run_id, 120)
            rows.append(row)
            assert row['state'] == 'running' and row['host_pid'] > 0
            assert row['image_id'] == IMAGE_ID and row['network'] == 'none'
            assert row['mount_count'] == 0 and row['readonly']
            assert row['memory_bytes'] == 1024**3 and row['cpus'] == 1
            assert row['user'] == '10001:10001'
            cid = row['container_id']
            env = json.loads(command('docker', 'inspect', cid, '--format',
                                     '{{json .Config.Env}}').stdout)
            names = {item.split('=', 1)[0] for item in env}
            assert not any(name.startswith('ETL_AI_') or 'PASSWORD' in name
                           or 'TOKEN' in name or 'SECRET' in name for name in names)
            assert command('docker', 'exec', cid, 'sh', '-c',
                           'test ! -e /run/secrets && test ! -e /work/.secrets').returncode == 0
        first, second = [row['container_id'] for row in rows]
        create = (
            'CREATE TABLE PROJECT_REGISTRY (PROJECT_TAG VARCHAR(20)); '
            "INSERT INTO PROJECT_REGISTRY VALUES ('ALPHA'); "
            'CREATE LOCAL TEMPORARY TABLE TEMP_CHECK (PROJECT_TAG VARCHAR(20)); '
            "INSERT INTO TEMP_CHECK VALUES ('ALPHA'); "
            'SELECT PROJECT_REGISTRY.PROJECT_TAG FROM PROJECT_REGISTRY '
            'JOIN TEMP_CHECK ON PROJECT_REGISTRY.PROJECT_TAG=TEMP_CHECK.PROJECT_TAG;'
        )
        a = sql(first, create)
        assert a.returncode == 0 and 'ALPHA' in a.stdout
        absent = sql(second, 'SELECT PROJECT_TAG FROM PROJECT_REGISTRY;')
        assert 'Table "PROJECT_REGISTRY" not found' in absent.stdout + absent.stderr
        b = sql(second, create.replace('ALPHA', 'BETA'))
        assert b.returncode == 0 and 'BETA' in b.stdout and 'ALPHA' not in b.stdout
        persisted = sql(first, 'SELECT PROJECT_TAG FROM PROJECT_REGISTRY;')
        assert persisted.returncode == 0 and 'ALPHA' in persisted.stdout
        assert 'BETA' not in persisted.stdout
        for row in rows:
            state = observe(row['run_id'], 0)
            assert state['state'] == 'running' and state['lease_expired']
            assert state['reconciliation_required'] and state['host_pid'] == row['host_pid']
            ended = stop(row['run_id'], 'P4-01c synthetic temporary DB probe complete')
            assert ended['state'] == 'exited' and ended['host_pid'] == 0
        passed = True
        print(json.dumps({'status': 'PASS', 'projects': 2,
                          'same_database_path_isolated': True,
                          'same_temp_table_name_isolated': True,
                          'network': 'none', 'credential_mounts': 0,
                          'formal_pool_connections_possible': False,
                          'lease_expiry_killed_process': False}))
    finally:
        if passed:
            for row in rows:
                command('docker', 'rm', row['container_id'])
        else:
            print(json.dumps({'status': 'FAILED', 'container_ids': [
                row['container_id'] for row in rows], 'scene_preserved': True}))


if __name__ == '__main__':
    main()
