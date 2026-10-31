"""Provision three dedicated Vertica trial users, with no object grants.

Only the stopped P0 lab may be started temporarily. Credentials are generated
and stored on the host, never copied from P0, printed, or passed in argv/env.
"""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

import p4_runtime_secrets as private
from p4_verifier_probe import FLOOR_KIB, IMAGE, LAB, inspect, memory_kib

ROOT = Path(__file__).resolve().parents[1]
START_RESERVE_KIB = 13 * 1024 * 1024 // 2
PROBE_DIGEST = 'dece81e294156b3afa6879c9147138ebc8e41ac825e1eef5a52fc9b724452efb'
ADMIN_CODE = '''import os,subprocess,sys
with open('/run/secrets/vertica_password') as f:
    os.environ['VSQL_PASSWORD']=f.read().strip()
result=subprocess.run(['/opt/vertica/bin/vsql','-X','-h','127.0.0.1','-p','5433',
    '-U','dbadmin','-d','AIServer','-v','ON_ERROR_STOP=1','-A','-t'],
    input=sys.stdin.read(),universal_newlines=True,
    stdout=subprocess.PIPE,stderr=subprocess.PIPE)
if result.returncode: sys.stderr.write('P4_ROLE_SQL_FAILED\\n')
else: sys.stdout.write(result.stdout)
sys.exit(result.returncode)
'''


def command(args, *, input_bytes=None, timeout=120):
    return subprocess.run(args, input=input_bytes, capture_output=True,
                          timeout=timeout, check=True)


def admin(sql, *, private_sql=False):
    result = subprocess.run(['docker', 'exec', '-i', LAB, 'python3', '-c', ADMIN_CODE],
                            input=sql.encode(), capture_output=True,
                            timeout=40, check=False)
    if result.returncode:
        raise RuntimeError('P4 role SQL failed; command and output withheld')
    return None if private_sql else result.stdout.decode().strip()


def role_exists(username):
    if username not in private.ROLES.values():
        raise RuntimeError('P4 role name invalid')
    count = admin("SELECT COUNT(*) FROM users WHERE user_name='" + username + "';")
    if count not in {'0', '1'}:
        raise RuntimeError('P4 role catalog count invalid')
    return count == '1'


def create_user_sql(username, password, salt):
    if (username not in private.ROLES.values()
            or not re.fullmatch(rb'[A-Za-z0-9_-]{64}', password)
            or len(salt) != 16):
        raise RuntimeError('P4 role creation input invalid')
    digest = hashlib.sha512(password + salt).hexdigest()
    return ("CREATE USER " + username + " IDENTIFIED BY 'sha512" +
            digest + "' SALT '" + salt.hex() + "';")


def probe(network, username, password):
    source = ROOT / 'scripts/P4TrialRoleProbe.java'
    if (not source.is_file() or source.is_symlink() or source.stat().st_size > 16 * 1024
            or hashlib.sha256(source.read_bytes()).hexdigest() != PROBE_DIGEST):
        raise RuntimeError('fixed P4 trial role probe changed')
    name = 'etl-ai-p4-role-probe-' + secrets.token_hex(5)
    result = subprocess.run([
        'docker', 'run', '--rm', '-i', '--pull=never', '--name', name,
        '--network', network, '--read-only', '--user', '10001:10001',
        '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
        '--pids-limit', '128', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700',
        '-v', f'{source}:/probe/{source.name}:ro,z',
        '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp',
        '-Djava.net.preferIPv4Stack=true',
        '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar',
        '/probe/' + source.name, username,
    ], input=password + b'\n', capture_output=True, timeout=120, check=False)
    if result.returncode:
        raise RuntimeError('P4 trial role login or P0 isolation failed; output withheld')
    try:
        value = json.loads(result.stdout)
    except (ValueError, UnicodeError) as error:
        raise RuntimeError('P4 trial role probe malformed') from error
    if value != {'status': 'ROLE_ISOLATED', 'read_only': True}:
        raise RuntimeError('P4 trial role probe rejected')


def run():
    state = inspect()
    if (state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('P4 lab must be stopped at original limits')
    if (memory_kib() < START_RESERVE_KIB or
            shutil.disk_usage('/home').free < 20 * 1024**3):
        raise RuntimeError('P4 role host resource gate failed')
    command(['docker', 'image', 'inspect', IMAGE])
    private.provision_once()
    network = 'etl-ai-p4-roles-' + secrets.token_hex(5)
    network_created = lab_started = lab_connected = False
    stop_watch = threading.Event()
    violation = threading.Event()
    minimum = memory_kib()

    def watch():
        nonlocal minimum
        while not stop_watch.wait(1):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB:
                violation.set()
                subprocess.run(['docker', 'stop', '--time', '1', LAB],
                               capture_output=True, check=False)
                return

    try:
        command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
        command(['docker', 'network', 'create', '--internal', network])
        network_created = True
        command(['docker', 'start', LAB], timeout=90)
        lab_started = True
        command(['docker', 'network', 'connect', '--alias', LAB, network, LAB])
        lab_connected = True
        for _ in range(90):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB + 512 * 1024:
                raise RuntimeError('P4 role host reserve below startup gate')
            if inspect()['State'].get('Health', {}).get('Status') == 'healthy':
                break
            time.sleep(1)
        else:
            raise RuntimeError('P4 role lab not healthy')
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            for role, username in private.ROLES.items():
                if violation.is_set():
                    raise RuntimeError('P4 role memory floor breached')
                password = private.read(role)
                try:
                    if not role_exists(username):
                        admin(create_user_sql(username, password, secrets.token_bytes(16)),
                              private_sql=True)
                    probe(network, username, password)
                finally:
                    password = b''
            if violation.is_set():
                raise RuntimeError('P4 role memory floor breached')
            return {'status': 'PASS', 'roles': list(private.ROLES.values()),
                    'p0_access': 'DENIED',
                    'minimum_available_gib': round(minimum / 1024**2, 2)}
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
    finally:
        stop_watch.set()
        if lab_connected:
            subprocess.run(['docker', 'network', 'disconnect', '-f', network, LAB],
                           capture_output=True, check=False)
        if lab_started:
            subprocess.run(['docker', 'stop', '--time', '10', LAB],
                           capture_output=True, check=False)
        if network_created:
            subprocess.run(['docker', 'network', 'rm', network],
                           capture_output=True, check=False)
        restore = subprocess.run(['docker', 'update', '--memory', '8g',
                                  '--memory-swap', '16g', LAB],
                                 capture_output=True, check=False)
        final = inspect()
        if (restore.returncode or final['State']['Running']
                or final['HostConfig']['Memory'] != 8 * 1024**3
                or final['HostConfig']['MemorySwap'] != 16 * 1024**3):
            raise RuntimeError('P4 role lab cleanup verification failed')


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print('P4 trial role provisioning refused: ' + str(error), file=__import__('sys').stderr)
        raise SystemExit(1) from None
