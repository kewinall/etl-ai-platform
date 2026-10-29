"""Exercise a fixed P2 release without touching the running etl-ai-trial project."""
import argparse
import copy
import hashlib
import http.cookiejar
import json
import re
import secrets
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from uuid import uuid4

import trial_ops as ops
import trial_recovery as recovery

PROJECT = 'etl-ai-p2-drill-' + uuid4().hex[:6]
ORIGIN = 'http://192.168.88.150:18444'
STATE = ops.ROOT / '.state' / PROJECT


def p1_snapshot():
    identity = (ops.ROOT / '.state' / 'current.json').read_bytes()
    containers = ops.run(['docker', 'ps', '--filter', 'label=com.docker.compose.project=etl-ai-trial',
                          '--format', '{{.ID}} {{.Names}}']).splitlines()
    schema = ops.run(['docker', 'exec', 'etl-ai-trial-db-1', 'psql', '-U', 'etl_ai', '-d', 'etl_ai',
                      '-Atc', 'SELECT name,digest FROM schema_migrations ORDER BY name'])
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open('http://192.168.88.150:18443/api/health/ready', timeout=10) as response:
        assert response.status == 200, 'P1 trial is not ready'
    return hashlib.sha256(identity).hexdigest(), sorted(containers), hashlib.sha256(schema.encode()).hexdigest()


def http_client():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    csrf = None

    def invoke(method, endpoint, body=None, expected=200):
        nonlocal csrf
        headers = {'Origin': ORIGIN}
        if method != 'GET':
            headers['Idempotency-Key'] = str(uuid4())
            if csrf:
                headers['X-CSRF-Token'] = csrf
        if isinstance(body, bytes):
            headers['Content-Type'] = 'application/octet-stream'
            data = body
        elif body is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(body).encode()
        else:
            data = None
        request = urllib.request.Request(ORIGIN + '/api' + endpoint, data=data, headers=headers, method=method)
        try:
            with opener.open(request, timeout=120) as response:
                assert response.status == expected, (endpoint, response.status)
                value = json.load(response)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f'{method} {endpoint}: HTTP {error.code} {error.read()[:500]!r}') from error
        if endpoint == '/auth/login':
            csrf = value['csrf_token']
        return value

    return invoke


def seed_intake(record):
    container = ops.compose(record, 'ps', '-q', 'api')
    temporary = '/tmp/p2-drill-activation-' + uuid4().hex
    ops.run(['docker', 'exec', container, 'python', '-m', 'app.bootstrap', '--output', temporary])
    activation = ops.run(['docker', 'exec', container, 'cat', temporary])
    ops.run(['docker', 'exec', container, 'rm', temporary])
    token = urllib.parse.unquote(urllib.parse.urlparse(activation).fragment.removeprefix('activate='))
    assert len(token) >= 32
    password = secrets.token_urlsafe(32)
    call = http_client()
    call('POST', '/auth/activate', {'username': 'owner', 'password': password, 'token': token})
    login = call('POST', '/auth/login', {'username': 'owner', 'password': password})
    project = call('POST', '/projects', {'name': 'P2 隔離復原驗收', 'owner_id': login['user']['id']}, 201)
    base = '/projects/' + project['id']
    call('PUT', base + '/members/' + login['user']['id'],
         {'roles': ['editor', 'source_owner', 'data_reader']})
    job = call('POST', base + '/jobs', {'name': '原始來源保留'}, 201)
    raw = 'region,customer_id\n北區,1\n'.encode()
    digest = hashlib.sha256(raw).hexdigest()
    intake = call('POST', base + '/jobs/' + job['id'] + '/intakes',
                  {'filename': 'original.csv', 'format': 'CSV', 'size_bytes': len(raw), 'digest': digest}, 201)
    route = base + '/intakes/' + intake['id']
    call('PUT', route + '/chunks/0', raw)
    call('POST', route + '/finalize', {})
    for _ in range(60):
        result = call('GET', route + '/discovery')
        if result['status'] == 'VALID':
            parsed = result['receipt']['result']['result']
            assert parsed['digest'] == digest and parsed['bytes'] == len(raw) and parsed['row_count'] == 1
            break
        if result['status'] in {'INVALID', 'UNKNOWN', 'FAILED'}:
            raise RuntimeError(f'parser did not validate the intake: {result["status"]}')
        time.sleep(2)
    else:
        raise RuntimeError('P2 intake parser timeout')
    return call, base, intake, digest


def verify_non_lan(image):
    code = '''import urllib.error,urllib.request
try:
    urllib.request.urlopen("http://web:8080/api/health/live",timeout=10)
except urllib.error.HTTPError as error:
    assert error.code==403, error.code
else:
    raise AssertionError("non-LAN client reached the gateway")'''
    ops.run(['docker', 'run', '--rm', '--network', PROJECT + '_edge', '--memory', '128m',
             image, 'python', '-c', code])


def verify_isolated_networks(record):
    for service in ops.platform_services(record):
        container = ops.compose(record, 'ps', '-q', service)
        details = json.loads(ops.run(['docker', 'inspect', container]))[0]
        names = set(details['NetworkSettings']['Networks'])
        assert names and all(name.startswith(PROJECT + '_') for name in names), (service, names)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--release', type=Path, required=True)
    args = parser.parse_args()
    if STATE.exists():
        raise RuntimeError(f'isolated drill state already exists: {STATE}; inspect it before a new run')
    with socket.socket() as sock:
        sock.bind(('192.168.88.150', 18444))
    p1_before = p1_snapshot()
    original = ops.load(args.release)
    ops.validate_release(original)
    release = copy.deepcopy(original)
    ports = release['config']['services']['web']['ports']
    assert len(ports) == 1 and ports[0]['host_ip'] == '192.168.88.150' and ports[0]['published'] == '18443'
    ports[0]['published'] = '18444'
    release['config']['services']['api']['environment']['ETL_AI_ORIGIN'] = ORIGIN
    networks = release['config']['networks']
    assert set(networks) == {'internal', 'edge'}
    for name, value in networks.items():
        assert value['name'] == 'etl-ai-trial_' + name
        value['name'] = PROJECT + '_' + name
    ops.PROJECT = PROJECT
    ops.ORIGIN = ORIGIN
    ops.STATE = STATE
    ops.VOLUME_RE = re.compile(r'^' + re.escape(PROJECT) + r'-(pgdata|artifacts|parser_scratch)-[a-z0-9-]+$')
    recovery.PROJECT = PROJECT
    recovery.STATE = STATE
    recovery.ROOT = STATE  # Separate restic key and repository; never use trial recovery state.
    STATE.mkdir(mode=0o700)
    ops.private_json(STATE / 'release.json', release)
    runtime = ops.secret_copies(release, STATE / 'seed-secrets', STATE / 'runtime-secrets')
    record = ops.make_record(release, secret_dir=runtime)
    ops.private_json(STATE / 'pending.json', record)
    ops.run(['docker', 'run', '--rm', '--network', 'none', '--user', '0:0', '--entrypoint', 'sh',
             '-v', record['volumes']['artifacts'] + ':/artifacts', release['images']['api'],
             '-c', 'chown 10001:10001 /artifacts && chmod 0700 /artifacts'])
    ops.start(record)
    verify_isolated_networks(record)
    ops.smoke(record)
    ops.private_json(STATE / 'current.json', record)
    (STATE / 'pending.json').unlink()
    verify_non_lan(release['images']['api'])
    assert p1_snapshot() == p1_before, 'P1 trial changed during isolated install'
    ops.app_command(record, 'resume')
    call, base, intake, digest = seed_intake(record)
    ops.compose(record, 'restart', 'api', 'parser')
    ops.smoke(record)
    assert call('GET', base + '/intakes/' + intake['id'] + '/discovery')['status'] == 'VALID'
    backup_path = recovery.backup_verify(record)
    backup = ops.load(backup_path)
    assert backup['status'] == 'COMPLETE'
    assert any(ops.load(path).get('status') == 'PASS' and ops.load(path).get('backup_id') == backup['id']
               for path in (STATE / 'evidence').glob('restore-*.json'))
    call('POST', base + '/jobs', {'name': '回復後應消失的作業'}, 201)
    recovery.rollback(backup_path)
    current = ops.current()
    assert current['volumes']['pgdata'] != record['volumes']['pgdata']
    assert current['volumes']['artifacts'] != record['volumes']['artifacts']
    assert len(call('GET', base + '/jobs')) == 1
    assert call('GET', base + '/intakes/' + intake['id'] + '/discovery')['status'] == 'VALID'
    assert ops.app_command(current, 'manifest')['intake_blobs']
    assert p1_snapshot() == p1_before, 'P1 trial changed during isolated recovery'
    result = {'status': 'PASS', 'release_commit':release['commit'], 'project':PROJECT,
              'origin':ORIGIN, 'fresh_install':True, 'lan_ready':True, 'non_lan_denied':True,
              'restart':True, 'intake_digest':digest, 'nonempty_backup':str(backup_path),
              'verified_restore':True, 'rollback_strategy':'new-isolated-volumes',
              'p1_unchanged':True, 'failed_scene_retained':True,
              'new_volumes':current['volumes'], 'old_volumes':record['volumes']}
    ops.private_json(STATE / 'evidence' / 'p2-isolated-result.json', result)
    ops.compose(current, 'stop', *ops.platform_services(current))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'P2 isolated drill failed; retained state for inspection: {error}', file=sys.stderr)
        raise
