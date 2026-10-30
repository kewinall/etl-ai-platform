"""Host-only P4 credential staging; never a web/API endpoint or runtime grant.

Credentials are typed on a local TTY, stored in a private, Git-ignored
folder, and remain unusable by the platform until a separate minimum-capability
Vertica test and execution gate are implemented and accepted.
"""
import argparse
import getpass
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from uuid import UUID

STORE = Path(__file__).resolve().parents[1] / '.secrets' / 'p4'
ROLES = {'runner': 'etl_ai_p0_runner', 'verifier': 'etl_ai_p0_verifier'}


def identity(value):
    return str(UUID(value))


def lookup(project_id, environment_id, connection_id):
    project_id, environment_id, connection_id = map(
        identity, (project_id, environment_id, connection_id))
    root = Path(__file__).resolve().parents[1]
    try:
        db_id = subprocess.run(
            ['docker', 'compose', '-p', 'etl-ai-trial', '-f', str(root / 'compose.yaml'),
             'ps', '-q', 'db'], check=True, capture_output=True, text=True).stdout.strip()
        if not db_id:
            raise RuntimeError('trial database not running')
        query = ("SELECT json_build_object('project_id',project_id,'environment_id',environment_id,"
                 "'id',id,'secret_id',secret_id,'credential_state',credential_state,'verified_at',verified_at,'version',version,'credential_source',credential_source,"
                 "'engine',engine,'endpoint_host',endpoint_host,'endpoint_port',endpoint_port,"
                 "'database_name',database_name,'mode',(SELECT mode FROM environments "
                 "WHERE project_id=environment_connections.project_id "
                 "AND id=environment_connections.environment_id)) "
                 "FROM environment_connections WHERE project_id='" + project_id +
                 "' AND environment_id='" + environment_id + "' AND id='" + connection_id + "'")
        output = subprocess.run(
            ['docker', 'exec', db_id, 'psql', '-X', '-A', '-t', '-U', 'etl_ai', '-d',
             'etl_ai', '-c', query], check=True, capture_output=True, text=True).stdout.strip()
        if not output:
            raise RuntimeError('connection reference not found')
        row = json.loads(output)
    except (subprocess.CalledProcessError, json.JSONDecodeError) as error:
        raise RuntimeError('isolated trial database lookup failed') from error
    if (tuple(identity(row[k]) for k in ('project_id', 'environment_id', 'id')) !=
            (project_id, environment_id, connection_id)):
        raise RuntimeError('connection scope mismatch')
    if (row['mode'] != 'TRIAL' or row['engine'] != 'VERTICA' or
            row['endpoint_host'] != 'vertica-lab' or row['endpoint_port'] != 5433):
        raise RuntimeError('connection is outside fixed trial destination')
    row['secret_id'] = identity(row['secret_id'])
    return row


def private_directory():
    parent = STORE.parent
    for location in (parent, STORE):
        if location == STORE and not location.exists():
            location.mkdir(mode=0o700)
        metadata = location.lstat()
        if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid()
                or stat.S_IMODE(metadata.st_mode) != 0o700):
            raise RuntimeError('credential directory ownership or mode invalid')


def secret_path(row, role):
    if role not in ROLES:
        raise RuntimeError('credential role invalid')
    return STORE / (identity(row['secret_id']) + '.' + role + '.json')


def stage(row, role, password):
    if row['credential_state'] != 'UNPROVISIONED':
        raise RuntimeError('only unprovisioned references may be staged')
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        raise RuntimeError('credential length invalid')
    private_directory()
    target = secret_path(row, role)
    data = json.dumps({'username': ROLES[role], 'password': password},
                      separators=(',', ':')).encode()
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        directory = os.open(STORE, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def remove_revoked(row):
    if row['credential_state'] != 'REVOKED':
        raise RuntimeError('revoke the catalog reference before deleting stored credentials')
    private_directory()
    targets = []
    for role in ROLES:
        target = secret_path(row, role)
        try:
            metadata = target.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or stat.S_IMODE(metadata.st_mode) != 0o600):
            raise RuntimeError('credential file ownership or mode invalid')
        targets.append(target)
    for target in targets:
        target.unlink()
    directory = os.open(STORE, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return len(targets)


def main():
    parser = argparse.ArgumentParser(description='Host-only trial Vertica credential staging')
    parser.add_argument('action', choices=('stage', 'remove-revoked'))
    parser.add_argument('--project-id', required=True)
    parser.add_argument('--environment-id', required=True)
    parser.add_argument('--connection-id', required=True)
    parser.add_argument('--role', choices=tuple(ROLES))
    args = parser.parse_args()
    row = lookup(args.project_id, args.environment_id, args.connection_id)
    if args.action == 'stage':
        if args.role is None or not sys.stdin.isatty():
            raise RuntimeError('staging requires a role and local interactive terminal')
        password = getpass.getpass('Vertica credential (hidden): ')
        stage(row, args.role, password)
        print('credential staged; connection remains unprovisioned and cannot write')
    else:
        if args.role is not None:
            raise RuntimeError('physical revocation removes both roles')
        count = remove_revoked(row)
        print(f'revoked credential files removed: {count}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'credential operation refused: {error}', file=sys.stderr)
        raise SystemExit(1) from None
