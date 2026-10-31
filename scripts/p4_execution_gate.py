"""Host-side pre-write eligibility check for a scoped P4 trial connection.

This check does not dispatch work or expose credentials. The future P4 worker
must invoke it immediately before each attempt, then fence the actual writer.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import p4_credentials as credentials
import p4_runtime_secrets as runtime_secrets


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


def task_binding_sql(task_id, worker_id, epoch, lease_token, phase='ISSUED'):
    """Build the exact lease, approval and immutable-attempt eligibility query."""
    if phase not in {'ISSUED', 'STAGING_STARTED'}:
        raise RuntimeError('invalid P4 task phase')
    task_id, worker_id = map(credentials.identity, (task_id, worker_id))
    if not isinstance(epoch, int) or epoch < 1:
        raise RuntimeError('invalid task epoch')
    if not isinstance(lease_token, str) or not 32 <= len(lease_token) <= 256 or '\n' in lease_token:
        raise RuntimeError('invalid task lease')
    lease_digest = hashlib.sha256(lease_token.encode()).hexdigest()
    started_joins = ("JOIN execution_write_intents w ON w.run_id=r.id "
                     "AND w.task_id=t.id AND w.epoch=t.epoch AND w.worker_id=t.worker_id "
                     "JOIN execution_publication_plans p ON p.intent_id=w.id "
                     "AND p.project_id=t.project_id AND p.run_id=r.id "
                     "JOIN execution_staging_attempts z ON z.intent_id=w.id "
                     "AND z.project_id=t.project_id AND z.run_id=r.id ") if phase == 'STAGING_STARTED' else ''
    grant_condition = ("x.state='CONSUMED' AND x.task_id=t.id AND x.epoch=t.epoch "
                       "AND x.consumed_at IS NOT NULL "
                       "AND w.run_fingerprint=r.fingerprint "
                       "AND p.candidate_id=r.candidate_id "
                       "AND p.environment_id=r.environment_id "
                       "AND p.connection_id=r.connection_id "
                       "AND z.bound_hpl_sha256=z.staging_manifest->>'bound_hpl_sha256' "
                       "AND z.staging_manifest_digest=z.staging_manifest->>'manifest_digest' "
                       "AND z.staging_manifest->>'run_id'=r.id::text "
                       "AND p.snapshot->>'staging_schema' IN "
                       "('etl_ai_p4_trial','etl_ai_p4_stage') "
                       "AND z.staging_manifest->>'staging_schema'=p.snapshot->>'staging_schema' "
                       "AND z.staging_manifest->>'staging_table'='stg_' || replace(r.id::text,'-','') "
                       if phase == 'STAGING_STARTED' else
                       "x.state='ISSUED' AND x.expires_at>now() ")
    attempt_fields = ("'staging_manifest_digest',z.staging_manifest_digest,"
                      "'bound_hpl_sha256',z.bound_hpl_sha256,"
                      "'staging_schema',p.snapshot->>'staging_schema',") if phase == 'STAGING_STARTED' else ''
    query = ("SELECT json_build_object('task_id',t.id,'run_id',r.id," + attempt_fields +
             "'project_id',t.project_id,"
             "'environment_id',t.environment_id,'connection_id',t.connection_id,"
             "'actor_id',t.created_by,'epoch',t.epoch) FROM queue_tasks t "
             "JOIN queue_control q ON q.singleton "
             "JOIN execution_runs r ON r.project_id=t.project_id AND r.id=t.run_id "
             "AND r.job_id=t.job_id AND r.revision_id=t.revision_id "
             "AND r.environment_id=t.environment_id AND r.connection_id=t.connection_id "
             "AND r.requested_by=t.created_by "
             "JOIN execution_grants x ON x.run_id=r.id " + started_joins +
             "JOIN approvals a ON a.project_id=r.project_id AND a.id=r.approval_id "
             "JOIN review_items s ON s.project_id=r.project_id AND s.id=a.review_id "
             "JOIN users u ON u.id=t.created_by "
             "JOIN memberships m ON m.project_id=t.project_id AND m.user_id=u.id "
             "JOIN environment_grants e ON e.project_id=t.project_id "
             "AND e.environment_id=t.environment_id AND e.user_id=u.id "
             "WHERE NOT q.paused AND " + grant_condition +
             "AND s.stage=4 AND s.status='APPROVED' "
             "AND a.fingerprint=r.snapshot->>'approval_fingerprint' "
             "AND NOT EXISTS(SELECT 1 FROM approval_invalidations i WHERE i.approval_id=a.id) "
             "AND u.active AND u.auth_version::text=r.snapshot->>'requester_auth_version' "
             "AND 'operator'=ANY(u.eligible_roles) AND 'operator'=ANY(m.roles) "
             "AND (('data_reader'=ANY(u.eligible_roles) AND 'data_reader'=ANY(m.roles)) "
             "OR ('source_owner'=ANY(u.eligible_roles) AND 'source_owner'=ANY(m.roles))) "
             "AND 'execute'=ANY(e.actions) "
             "AND t.id='" + task_id + "' AND t.worker_id='" + worker_id +
             "' AND t.epoch=" + str(epoch) + " AND t.lease_digest='" + lease_digest +
             "' AND t.kind='HOP' AND t.purpose='P4_EXECUTION' "
             "AND t.status='RUNNING' AND t.connection_id IS NOT NULL "
             "AND t.heartbeat_at>now()-interval '20 seconds'")
    return query


def task_binding(task_id, worker_id, epoch, lease_token, phase='ISSUED'):
    """Derive scope and actor from one live P4 task; never accept actor from CLI."""
    query = task_binding_sql(task_id, worker_id, epoch, lease_token, phase)
    task_id = credentials.identity(task_id)
    root = Path(__file__).resolve().parents[1]
    db_id = subprocess.run(
        ['docker', 'compose', '-p', 'etl-ai-trial', '-f', str(root / 'compose.yaml'),
         'ps', '-q', 'db'], check=True, capture_output=True, text=True).stdout.strip()
    if not db_id:
        raise RuntimeError('trial database unavailable')
    result = subprocess.run(
        ['docker', 'exec', db_id, 'psql', '-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1',
         '-U', 'etl_ai', '-d', 'etl_ai', '-c', query],
        check=True, capture_output=True, text=True)
    if not result.stdout.strip():
        raise RuntimeError('P4 task lease not current')
    row = json.loads(result.stdout)
    if (row['task_id'] != task_id or row['epoch'] != epoch or
            any(not row.get(key) for key in ('run_id','project_id','environment_id',
                                             'connection_id','actor_id'))):
        raise RuntimeError('P4 task binding invalid')
    if phase == 'STAGING_STARTED' and any(
            not isinstance(row.get(key), str) or
            not re.fullmatch(r'[0-9a-f]{64}', row[key])
            for key in ('staging_manifest_digest', 'bound_hpl_sha256')):
        raise RuntimeError('P4 staging binding invalid')
    if (phase == 'STAGING_STARTED' and row.get('staging_schema') not in
            {'etl_ai_p4_trial', 'etl_ai_p4_stage'}):
        raise RuntimeError('P4 staging destination invalid')
    return row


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


def checked_connection(project_id, environment_id, connection_id, actor_id,
                       staging_schema=None):
    row = credentials.lookup(project_id, environment_id, connection_id)
    if row['credential_state'] != 'ACTIVE' or not row.get('verified_at'):
        raise RuntimeError('connection not verified and active')
    if row['database_name'] != 'AIServer':
        raise RuntimeError('trial database destination mismatch')
    if not execute_grant(project_id, environment_id, actor_id):
        raise RuntimeError('execute grant denied')
    source = row.get('credential_source', 'STAGED_HOST')
    if staging_schema not in {None, 'etl_ai_p4_trial', 'etl_ai_p4_stage'}:
        raise RuntimeError('P4 staging destination invalid')
    if source not in {'P0_LAB', 'STAGED_HOST'}:
        raise RuntimeError('unknown credential source')
    if staging_schema == 'etl_ai_p4_stage':
        for role in ('runner', 'verifier', 'fencer'):
            runtime_secrets.read(role)
    elif source == 'P0_LAB':
        p0_lab_credentials_present()
    else:
        for role in ('runner', 'verifier'):
            credential_present(row, role)
    result = {'result': 'P4_CONNECTION_GATE_PASS', 'project_id': str(row['project_id']),
              'environment_id': str(row['environment_id']), 'connection_id': str(row['id']),
              'write_authorized': False}
    # Keep the catalog identity private while comparing both reads. The public
    # result must never include the secret identifier or credential metadata.
    snapshot = tuple(row.get(key) for key in (
        'project_id', 'environment_id', 'id', 'secret_id', 'version',
        'credential_state', 'credential_source', 'verified_at', 'engine',
        'endpoint_host', 'endpoint_port', 'database_name', 'mode'))
    return result, snapshot


def check(project_id, environment_id, connection_id, actor_id):
    return checked_connection(project_id, environment_id, connection_id, actor_id)[0]


def check_task(task_id, worker_id, epoch, lease_token):
    binding = task_binding(task_id, worker_id, epoch, lease_token)
    scope = (binding['project_id'], binding['environment_id'],
             binding['connection_id'], binding['actor_id'])
    stage_mode = os.environ.get('ETL_AI_P4_RUNTIME_STAGE')
    if stage_mode not in {None, 'enabled'}:
        raise RuntimeError('P4 runtime stage mode invalid')
    staging_schema = 'etl_ai_p4_stage' if stage_mode == 'enabled' else 'etl_ai_p4_trial'
    result, first = checked_connection(*scope, staging_schema)
    # A revoke, pause, or worker fence during the connection check must fail.
    if task_binding(task_id, worker_id, epoch, lease_token) != binding:
        raise RuntimeError('P4 task changed during check')
    # Re-evaluate current authorization and credential metadata after the
    # lease read. A revoke or permission withdrawal during the first check
    # must not produce a passing pre-write result.
    _, second = checked_connection(*scope, staging_schema)
    if second != first:
        raise RuntimeError('P4 connection changed during check')
    if task_binding(task_id, worker_id, epoch, lease_token) != binding:
        raise RuntimeError('P4 task changed during check')
    return {**result, 'result': 'P4_TASK_BOUND_CHECK_PASS',
            'task_id': binding['task_id'], 'run_id': binding['run_id'], 'epoch': epoch}


def check_started_task(task_id, worker_id, epoch, lease_token):
    """Recheck a consumed intent and unique attempt immediately before Hop."""
    binding = task_binding(task_id, worker_id, epoch, lease_token,
                           phase='STAGING_STARTED')
    stage_mode = os.environ.get('ETL_AI_P4_RUNTIME_STAGE')
    if stage_mode not in {None, 'enabled'} or binding['staging_schema'] != (
            'etl_ai_p4_stage' if stage_mode == 'enabled' else 'etl_ai_p4_trial'):
        raise RuntimeError('P4 started stage mode changed')
    scope = (binding['project_id'], binding['environment_id'],
             binding['connection_id'], binding['actor_id'])
    result, first = checked_connection(*scope, binding['staging_schema'])
    if task_binding(task_id, worker_id, epoch, lease_token,
                    phase='STAGING_STARTED') != binding:
        raise RuntimeError('P4 staging task changed during check')
    _, second = checked_connection(*scope, binding['staging_schema'])
    if second != first:
        raise RuntimeError('P4 connection changed during check')
    if task_binding(task_id, worker_id, epoch, lease_token,
                    phase='STAGING_STARTED') != binding:
        raise RuntimeError('P4 staging task changed during check')
    return {**result, 'result': 'P4_STAGING_BOUND_CHECK_PASS',
            'task_id': binding['task_id'], 'run_id': binding['run_id'],
            'epoch': epoch,
            'staging_manifest_digest': binding['staging_manifest_digest'],
            'bound_hpl_sha256': binding['bound_hpl_sha256'],
            'staging_schema': binding['staging_schema'],
            'write_authorized': False}


def main():
    parser = argparse.ArgumentParser(description='P4 trial task-bound pre-write check (no grant)')
    parser.add_argument('--task-id', required=True)
    parser.add_argument('--worker-id', required=True)
    parser.add_argument('--epoch', required=True, type=int)
    args = parser.parse_args()
    try:
        lease_token = sys.stdin.readline(257).rstrip('\n')
        print(json.dumps(check_task(args.task_id, args.worker_id,
                                    args.epoch, lease_token)))
    except (OSError, ValueError, KeyError, RuntimeError,
            subprocess.SubprocessError) as error:
        print('P4 connection gate refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
