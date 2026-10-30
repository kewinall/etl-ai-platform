"""One-shot P4 trial verifier check; no credential file or write capability."""
import hashlib
import json
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

LAB = 'vertica-lab'
IMAGE = 'sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4'
ROLE_FILES = {'verifier': 'etl_ai_p0_verifier', 'runner': 'etl_ai_p0_runner'}
ROLE_SOURCES = {'verifier': 'P4VerifierProbe.java', 'runner': 'P4RunnerProbe.java'}
ROLE_SOURCE_DIGESTS = {
    'verifier': 'e5f302199ddf91cdc458787d651cb3360c66aa96c40774c9704a30136dc354e0',
    'runner': '62e68d530200d1268e01e9cd4121f34db1516fb63395168eeb5515ffc59bef5c',
}
FLOOR_KIB = 3 * 1024 * 1024


def command(args, *, input_bytes=None, timeout=40):
    return subprocess.run(args, input=input_bytes, capture_output=True, timeout=timeout, check=True)


def memory_kib():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1])
    raise RuntimeError('host memory unavailable')


def inspect():
    return json.loads(command(['docker', 'inspect', LAB]).stdout)[0]


def fixed_source(role):
    source = Path(__file__).with_name(ROLE_SOURCES[role])
    if (not source.is_file() or source.is_symlink() or source.stat().st_size > 128 * 1024
            or hashlib.sha256(source.read_bytes()).hexdigest() != ROLE_SOURCE_DIGESTS[role]):
        raise RuntimeError('fixed probe source changed')
    return source


def run_roles(roles=('verifier',), *, before_role=None):
    roles = tuple(roles)
    if not roles or len(roles) != len(set(roles)) or any(role not in ROLE_FILES for role in roles):
        raise RuntimeError('unsupported trial roles')
    if before_role is not None and not callable(before_role):
        raise RuntimeError('role guard invalid')
    for role in roles:
        fixed_source(role)
    state = inspect()
    if state['State']['Running'] or state['HostConfig']['Memory'] != 8 * 1024**3 or state['HostConfig']['MemorySwap'] != 16 * 1024**3:
        raise RuntimeError('lab must be stopped at original resource limits')
    if memory_kib() < 7 * 1024 * 1024:  # keep measured lab, 512 MiB worker and 3 GiB reserve
        raise RuntimeError('host memory preflight failed')
    if shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('host disk preflight failed')
    command(['docker', 'image', 'inspect', IMAGE])
    network = 'etl-ai-p4-verifier-' + secrets.token_hex(5)
    worker = network + '-worker'
    network_created = False
    lab_started = False
    lab_connected = False
    minimum = memory_kib()
    violation = threading.Event()
    stop_watch = threading.Event()

    def watch():
        nonlocal minimum
        while not stop_watch.wait(1):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB:
                violation.set()
                subprocess.run(['docker', 'stop', '--time', '1', worker], check=False, capture_output=True)
                subprocess.run(['docker', 'stop', '--time', '1', LAB], check=False, capture_output=True)
                return

    try:
        command(['docker', 'update', '--memory', '6g', '--memory-swap', '6g', LAB])
        command(['docker', 'network', 'create', '--internal', network])
        network_created = True
        command(['docker', 'start', LAB], timeout=90)
        lab_started = True
        command(['docker', 'network', 'connect', '--alias', LAB, network, LAB])
        lab_connected = True
        ready = False
        for _ in range(90):
            minimum = min(minimum, memory_kib())
            if minimum < FLOOR_KIB + 512 * 1024:
                raise RuntimeError('insufficient memory while waiting for lab')
            health = inspect()['State'].get('Health', {}).get('Status')
            if health == 'healthy':
                ready = True
                break
            time.sleep(1)
        if not ready:
            raise RuntimeError('Vertica lab health check did not pass')
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        results = {}
        try:
            for role in roles:
                if violation.is_set():
                    raise RuntimeError('3 GiB memory floor breached')
                source = fixed_source(role)
                if before_role is not None:
                    before_role(role)
                secret = '/data/etl-ai-p0-secrets/' + ROLE_FILES[role]
                marker = (role.upper() + '_SELECT_PASS').encode()
                # Read only the specifically authorized P0 trial role secret. It
                # stays in host memory and is passed to one worker through stdin.
                credential = command(['docker', 'exec', LAB, 'python3', '-c',
                                      "from pathlib import Path; import sys; sys.stdout.buffer.write(Path('" + secret + "').read_bytes())"])
                password = credential.stdout.strip()
                credential = None
                try:
                    if not 1 <= len(password) <= 128 or b'\n' in password or b'\r' in password:
                        raise RuntimeError('trial credential format invalid')
                    fixed_source(role)
                    if before_role is not None:
                        before_role(role)
                    result = subprocess.run([
                        'docker', 'run', '--rm', '-i', '--name', worker,
                        '--network', network, '--user', '10001:10001', '--read-only',
                        '--memory', '512m', '--memory-swap', '512m', '--cpus', '1',
                        '--pids-limit', '128', '--cap-drop', 'ALL',
                        '--security-opt', 'no-new-privileges', '--tmpfs', '/tmp:rw,noexec,nosuid,size=64m',
                        '--mount', f'type=bind,source={source},target=/probe/{source.name},readonly',
                        '--entrypoint', 'java', IMAGE, '-Xmx192m', '-Duser.home=/tmp', '-Djava.net.preferIPv4Stack=true',
                        '-cp', '/opt/hop/lib/jdbc/vertica-jdbc.jar', '/probe/' + source.name],
                        input=password + b'\n', capture_output=True, timeout=120, check=False)
                finally:
                    password = b''
                if violation.is_set():
                    raise RuntimeError('3 GiB memory floor breached')
                if result.returncode != 0 or result.stdout.strip() != marker:
                    diagnostics = result.stderr + result.stdout
                    categories = {
                        'java_source': b'error: ', 'java_class': b'ClassNotFoundException',
                        'network': b'Connection refused', 'dns': b'UnknownHostException',
                        'authentication': b'Authentication failed', 'permission': b'Permission denied',
                        'read_only': b'read-only', 'sql': b'Exception',
                    }
                    category = next((name for name, item in categories.items() if item in diagnostics), 'unknown')
                    hints = {name: item in diagnostics for name, item in {
                        'loopback': b'127.0.0.1', 'lab_name': b'vertica-lab',
                        'ipv6': b'IPv6', 'jdbc': b'Vertica', 'timeout': b'timed out'}.items()}
                    raise RuntimeError(f'isolated {role} SELECT failed ({category}, exit={result.returncode}, hints={hints}); output withheld')
                results[role] = {'result': marker.decode(), 'role': ROLE_FILES[role],
                                 'endpoint': 'vertica-lab:5433/AIServer', 'image': IMAGE,
                                 'network': 'private internal', 'credential_copy': False}
        finally:
            stop_watch.set()
            watcher.join(timeout=3)
        if violation.is_set():
            raise RuntimeError('3 GiB memory floor breached')
        for item in results.values():
            item['minimum_available_gib'] = round(minimum / 1024**2, 2)
        return results
    finally:
        stop_watch.set()
        subprocess.run(['docker', 'stop', '--time', '1', worker], check=False, capture_output=True)
        if lab_connected:
            subprocess.run(['docker', 'network', 'disconnect', '-f', network, LAB], check=False, capture_output=True)
        if lab_started:
            subprocess.run(['docker', 'stop', '--time', '10', LAB], check=False, capture_output=True)
        if network_created:
            subprocess.run(['docker', 'network', 'rm', network], check=False, capture_output=True)
        restore = subprocess.run(['docker', 'update', '--memory', '8g', '--memory-swap', '16g', LAB], check=False, capture_output=True)
        final = inspect()
        leftover = subprocess.run(['docker', 'network', 'inspect', network], check=False, capture_output=True)
        if (restore.returncode != 0 or final['State']['Running'] or
                final['HostConfig']['Memory'] != 8 * 1024**3 or
                final['HostConfig']['MemorySwap'] != 16 * 1024**3 or leftover.returncode == 0):
            raise RuntimeError('P4 lab cleanup verification failed')


def run(role='verifier'):
    return run_roles((role,))[role]


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print('P4 verifier probe failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None
