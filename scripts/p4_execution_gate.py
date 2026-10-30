"""Host-side pre-write eligibility check for a scoped P4 trial connection.

This check does not dispatch work or expose credentials. The future P4 worker
must invoke it immediately before each attempt, then fence the actual writer.
"""
import argparse
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import p4_credentials as credentials


def execute_grant(project_id, environment_id, actor_id):
    project_id, environment_id, actor_id = map(
        credentials.identity, (project_id, environment_id, actor_id))
    root = Path(__file__).resolve().parents[1]
    db_id = subprocess.run(
        ['docker', 'compose', '-p', 'etl-ai-trial', '-f', str(root / 'compose.yaml'),
         'ps', '-q', 'db'], check=True, capture_output=True, text=True).stdout.strip()
    if not db_id:
        raise RuntimeError('trial database unavailable')
    query = ("SELECT EXISTS(SELECT 1 FROM users u "
             "JOIN memberships m ON m.user_id=u.id "
             "JOIN environment_grants g ON g.user_id=u.id AND "
             "g.project_id=m.project_id WHERE u.id='" + actor_id +
             "' AND m.project_id='" + project_id +
             "' AND g.environment_id='" + environment_id +
             "' AND u.active AND 'operator'=ANY(u.eligible_roles) "
             "AND 'operator'=ANY(m.roles) AND 'execute'=ANY(g.actions))")
    result = subprocess.run(
        ['docker', 'exec', db_id, 'psql', '-X', '-A', '-t', '-U', 'etl_ai',
         '-d', 'etl_ai', '-c', query], check=True, capture_output=True, text=True)
    return result.stdout.strip() == 't'


def credential_present(row, role):
    store = credentials.STORE
    for directory in (store.parent, store):
        metadata = directory.lstat()
        if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid()
                or stat.S_IMODE(metadata.st_mode) != 0o700):
            raise RuntimeError('credential directory not private')
    target = credentials.secret_path(row, role)
    metadata = target.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o600):
        raise RuntimeError('credential file not private')
    # Verify the record shape without returning the password. O_NOFOLLOW also
    # prevents a file replacement with a symlink between lstat and open.
    descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor) as source:
        opened = os.fstat(source.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                or stat.S_IMODE(opened.st_mode) != 0o600 or opened.st_size > 4096):
            raise RuntimeError('credential file changed or oversized')
        record = json.load(source)
    if (not isinstance(record, dict) or record.get('username') != credentials.ROLES[role]
            or not isinstance(record.get('password'), str)
            or not 1 <= len(record['password']) <= 128):
        raise RuntimeError('credential record invalid')


def p0_lab_credentials_present():
    state = subprocess.run(['docker', 'inspect', 'vertica-lab', '--format',
                            '{{.State.Status}}'], check=True, capture_output=True, text=True)
    if state.stdout.strip() != 'running':
        raise RuntimeError('P0 trial lab is not running')
    code = ("import json,os,stat; p='/data/etl-ai-p0-secrets'; "
            "names=('etl_ai_p0_runner','etl_ai_p0_verifier'); "
            "r=os.lstat(p); uid=os.getuid(); "
            "ok=stat.S_ISDIR(r.st_mode) and r.st_uid==uid and "
            "stat.S_IMODE(r.st_mode)==0o700; "
            "ok=ok and all(stat.S_ISREG(os.lstat(p+'/'+n).st_mode) and "
            "os.lstat(p+'/'+n).st_uid==uid and "
            "stat.S_IMODE(os.lstat(p+'/'+n).st_mode)==0o600 for n in names); "
            "print(json.dumps({'private':ok}))")
    result = subprocess.run(['docker', 'exec', 'vertica-lab', 'python3', '-c', code],
                            check=True, capture_output=True, text=True)
    if json.loads(result.stdout) != {'private': True}:
        raise RuntimeError('P0 trial credentials are not private')


def check(project_id, environment_id, connection_id, actor_id):
    row = credentials.lookup(project_id, environment_id, connection_id)
    if row['credential_state'] != 'ACTIVE' or not row.get('verified_at'):
        raise RuntimeError('connection not verified and active')
    if row['database_name'] != 'AIServer':
        raise RuntimeError('trial database destination mismatch')
    if not execute_grant(project_id, environment_id, actor_id):
        raise RuntimeError('execute grant denied')
    source = row.get('credential_source', 'STAGED_HOST')
    if source == 'P0_LAB':
        p0_lab_credentials_present()
    elif source == 'STAGED_HOST':
        for role in ('runner', 'verifier'):
            credential_present(row, role)
    else:
        raise RuntimeError('unknown credential source')
    return {'result': 'P4_CONNECTION_GATE_PASS', 'project_id': str(row['project_id']),
            'environment_id': str(row['environment_id']), 'connection_id': str(row['id'])}


def main():
    parser = argparse.ArgumentParser(description='P4 trial pre-write gate (no dispatch)')
    parser.add_argument('--project-id', required=True)
    parser.add_argument('--environment-id', required=True)
    parser.add_argument('--connection-id', required=True)
    parser.add_argument('--actor-id', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.project_id, args.environment_id,
                               args.connection_id, args.actor_id)))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('P4 connection gate refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
