"""Encrypted local backups and isolated, verified recovery for P1 maintenance."""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tarfile
import time
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

from trial_ops import (
    PROJECT,
    ROOT,
    STATE,
    app_command,
    compose,
    create_volume,
    current,
    load,
    make_record,
    now,
    private_json,
    resource_gate,
    run,
    secret_copies,
    smoke,
    start,
    stop_dispatch,
    validate_release,
    writer_services,
)


def file_hash(path):
    hasher = hashlib.sha256()
    with path.open('rb') as file:
        while chunk:=file.read(1024*1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def restic_env():
    key = ROOT/'.secrets'/'recovery_password'
    key.parent.mkdir(exist_ok=True,mode=0o700)
    if not key.exists():
        fd = os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as file:
            file.write(secrets.token_urlsafe(48))
    if key.is_symlink() or key.stat().st_mode & 0o077:
        raise RuntimeError('recovery key must be private regular file')
    repository = STATE/'recovery-repository'
    env = dict(os.environ,RESTIC_REPOSITORY=str(repository),RESTIC_PASSWORD_FILE=str(key),
               RESTIC_CACHE_DIR=str(STATE/'restic-cache'))
    if not repository.exists():
        run(['restic','init'],env=env)
    elif not (repository/'config').is_file():
        raise RuntimeError('existing recovery repository is not initialized; refusing replacement')
    return env


def validate_bundle(path):
    expected = {'database.dump','artifacts.tar','db_password','identity_key','manifest.json'}
    with tarfile.open(path,'r') as archive:
        members = archive.getmembers()
        if {m.name for m in members}!=expected or len(members)!=len(expected) or any(not m.isfile() for m in members):
            raise RuntimeError('backup bundle member contract violated')


def validate_artifact_tar(path):
    with tarfile.open(path,'r') as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts
            prefix = parts[0] if parts else ''
            depth = {'sources':6,'intakes':5}.get(prefix,2)
            if member.name.startswith('/') or '..' in parts or not (member.isfile() or member.isdir()) or len(parts)>depth:
                raise RuntimeError('unsafe artifact archive member')
            for part in (parts[1:] if prefix in {'sources','intakes'} else parts):
                try:
                    if str(UUID(part))!=part:
                        raise ValueError('noncanonical UUID')
                except ValueError:
                    raise RuntimeError('artifact storage path is not UUID based') from None
            if member.isfile() and len(parts)!=depth:
                raise RuntimeError('artifact file outside project/id path')


def export_file(record,name,destination):
    with destination.open('wb') as output:
        run(['docker','run','--rm','--network','none','--entrypoint','cat',
             '-v',f'{record["secret_dir"]}/{name}:/secret:ro,z',record['release']['images']['api'],'/secret'],stdout=output)
    os.chmod(destination,0o600)


def restore_verified(backup):
    resource_gate(2)
    if backup.get('status') not in {'CAPTURED','COMPLETE'} or not backup.get('snapshot'):
        raise RuntimeError('backup is not captured')
    identifier = uuid4().hex
    work = STATE/'recovery-staging'/identifier
    work.mkdir(parents=True,mode=0o700)
    bundle = work/'bundle.tar'
    with bundle.open('wb') as output:
        run(['restic','dump',backup['snapshot'],'/bundle.tar'],env=restic_env(),stdout=output)
    if file_hash(bundle)!=backup['bundle_sha256']:
        raise RuntimeError('restored encrypted bundle hash mismatch')
    validate_bundle(bundle)
    with tarfile.open(bundle,'r') as archive:
        archive.extractall(work,filter='data')
    manifest = load(work/'manifest.json')
    for name,expected in manifest['files'].items():
        if name not in {'database.dump','artifacts.tar','db_password','identity_key'} or file_hash(work/name)!=expected:
            raise RuntimeError('restored backup file hash mismatch')
    if set(manifest['files'])!={'database.dump','artifacts.tar','db_password','identity_key'}:
        raise RuntimeError('backup files incomplete')
    validate_artifact_tar(work/'artifacts.tar')
    release = manifest['source']['release']
    validate_release(release)
    volumes = {key:f'{PROJECT}-{key}-restore-{identifier}' for key in ('pgdata','artifacts')}
    for volume in volumes.values():
        create_volume(volume)
    runtime = secret_copies(release,work,STATE/'runtime-secrets'/identifier)
    network = f'{PROJECT}-verify-{identifier}'
    container = network+'-db'
    run(['docker','network','create','--internal','--label',f'com.docker.compose.project={PROJECT}',network])
    run(['docker','run','--rm','--network','none','--user','0:0','--entrypoint','sh',
         '-v',volumes['artifacts']+':/artifacts',release['images']['api'],'-c','chown 10001:10001 /artifacts && chmod 0700 /artifacts'])
    with (work/'artifacts.tar').open('rb') as input_file:
        subprocess.run(['docker','run','--rm','-i','--network','none','--entrypoint','tar',
                        '-v',volumes['artifacts']+':/artifacts',release['images']['api'],
                        '-xf','-','-C','/artifacts','--no-same-owner'],stdin=input_file,stdout=subprocess.DEVNULL,check=True)
    run(['docker','run','-d','--name',container,'--network',network,'--network-alias','db','--memory','1g',
         '--label',f'com.docker.compose.project={PROJECT}',
         '-v',volumes['pgdata']+':/var/lib/postgresql/data','-v',f'{runtime}/db_password:/run/secrets/db_password:ro,z',
         '-e','POSTGRES_DB=etl_ai','-e','POSTGRES_USER=etl_ai','-e','POSTGRES_PASSWORD_FILE=/run/secrets/db_password',
         '-e','POSTGRES_HOST_AUTH_METHOD=scram-sha-256',release['images']['db']])
    try:
        for _ in range(40):
            try:
                run(['docker','exec',container,'pg_isready','-h','127.0.0.1','-U','etl_ai','-d','etl_ai'])
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise RuntimeError('restore DB readiness timeout')
        with (work/'database.dump').open('rb') as input_file:
            subprocess.run(['docker','exec','-i',container,'pg_restore','--exit-on-error','--no-owner','--no-acl','-U','etl_ai','-d','etl_ai'],
                           stdin=input_file,stdout=subprocess.DEVNULL,check=True)
        check_args = ['docker','run','--rm','--network',network,'--memory','512m',
                      '-e','ETL_AI_DATABASE_HOST=db','-e','ETL_AI_DATABASE_PASSWORD_FILE=/run/secrets/db_password',
                      '-e','ETL_AI_IDENTITY_KEY_FILE=/run/secrets/identity_key',
                      '-v',f'{runtime}/db_password:/run/secrets/db_password:ro,z',
                      '-v',f'{runtime}/identity_key:/run/secrets/identity_key:ro,z',
                      '-v',volumes['artifacts']+':/var/lib/etl-ai/artifacts',release['images']['api']]
        restored = json.loads(run([*check_args,'python','-m','app.ops_contract','manifest']))
        if restored!=manifest['database']:
            raise RuntimeError('restored tables/sequences/artifacts differ from backup point')
        run([*check_args,'python','-m','app.ops_contract','ready'])
        private_json(STATE/'evidence'/f'restore-{identifier}.json',{'status':'PASS','observed_at':now(),
                     'backup_id':backup['id'],'volumes':volumes,'database':restored})
    except Exception:
        private_json(work/'FAILED.json',{'container':container,'network':network,'volumes':volumes,'observed_at':now()})
        raise
    # Verified volumes are retained; a failed restore also retains its container
    # and network for diagnosis. No volume deletion occurs in this module.
    run(['docker','stop',container]); run(['docker','rm',container]); run(['docker','network','rm',network])
    shutil.rmtree(work)
    return make_record(release,volumes,runtime)


def backup_verify(record,resume=True):
    resource_gate(2)
    stop_dispatch(record)
    compose(record,'stop',*writer_services(record))
    identifier = uuid4().hex
    work = STATE/'backup-staging'/identifier
    work.mkdir(parents=True,mode=0o700)
    captured_at = now()
    # With API/outbox stopped and dispatch paused/no active slots, all tables
    # and immutable blobs stay fixed throughout this P1 maintenance snapshot.
    database = app_command(record,'manifest')
    db = compose(record,'ps','-q','db')
    with (work/'database.dump').open('wb') as output:
        run(['docker','exec',db,'pg_dump','-U','etl_ai','-Fc','--no-owner','--no-acl','etl_ai'],stdout=output)
    with (work/'artifacts.tar').open('wb') as output:
        run(['docker','run','--rm','--network','none','--entrypoint','tar',
             '-v',record['volumes']['artifacts']+':/artifacts:ro',record['release']['images']['api'],'-cf','-','-C','/artifacts','.'],stdout=output)
    validate_artifact_tar(work/'artifacts.tar')
    for name in ('db_password','identity_key'):
        export_file(record,name,work/name)
    files = {name:file_hash(work/name) for name in ('database.dump','artifacts.tar','db_password','identity_key')}
    private_json(work/'manifest.json',{'source':record,'snapshot_at':captured_at,'files':files,'database':database})
    bundle = work/'bundle.tar'
    with tarfile.open(bundle,'w') as archive:
        for name in [*files,'manifest.json']:
            archive.add(work/name,arcname=name,recursive=False)
    env = restic_env()
    with bundle.open('rb') as input_file:
        result = subprocess.run(['restic','backup','--stdin','--stdin-filename','bundle.tar','--tag',PROJECT,'--json'],
                                stdin=input_file,capture_output=True,env=env,check=True)
    summary = [json.loads(line) for line in result.stdout.decode().splitlines() if line.strip()]
    snapshot = next(row['snapshot_id'] for row in summary if row.get('message_type')=='summary')
    backup = {'id':identifier,'status':'CAPTURED','snapshot':snapshot,'snapshot_at':captured_at,
              'bundle_sha256':file_hash(bundle),'source':record}
    backup_path = STATE/'backups'/f'{identifier}.json'
    private_json(backup_path,backup)
    run(['restic','check','--read-data'],env=env)
    restored = restore_verified(backup)
    backup.update(status='COMPLETE',verified_at=now(),verified_restore=restored)
    private_json(backup_path,backup)
    private_json(STATE/'last-good-backup.json',{'path':str(backup_path),'snapshot_at':captured_at,'verified_at':backup['verified_at']})
    shutil.rmtree(work)
    if resume:
        compose(record,'up','-d','--no-build','--pull','never',*writer_services(record))
        # Older fixed web images resolve api only when Nginx starts. A writer
        # recreation can change its address even though the backup is valid.
        compose(record,'restart','web')
        smoke(record)
    print(json.dumps({'backup':'COMPLETE','record':str(backup_path),'dispatch':'paused; no automatic replay'}))
    return backup_path


def rollback(backup_path=None):
    pending = STATE/'pending.json'
    source = load(pending) if pending.exists() else current()
    target = current() if pending.exists() else load(STATE/'previous.json') if (STATE/'previous.json').exists() else None
    resource_gate(2)
    stop_dispatch(source)
    installed = app_command(source,'manifest')['schema']
    # A failed atomic migration can leave the previous schema intact. Use the
    # matching release to verify that checkpoint, while retaining the failed
    # deployment record and its volumes as the scene being recovered.
    checkpoint_source = source
    if installed!=source['release']['schema']:
        if not target or installed!=target['release']['schema']:
            raise RuntimeError('no known release matches installed schema; retain scene for manual recovery')
        checkpoint_source = make_record(target['release'],source['volumes'],source['secret_dir'])
    checkpoint = backup_verify(checkpoint_source,resume=False)
    if backup_path:
        chosen = load(backup_path)
        if chosen['status']!='COMPLETE':
            raise RuntimeError('rollback requires a COMPLETE verified backup')
        target = restore_verified(chosen)
        strategy = 'new-isolated-volumes'
    elif target and installed==target['release']['schema']:
        target = make_record(target['release'],source['volumes'],source['secret_dir'])
        strategy = 'compatible-image-only'
    else:
        if not target or not target.get('backup_record'):
            raise RuntimeError('incompatible schema: explicit verified --backup required; no destructive fallback')
        chosen = load(Path(target['backup_record']))
        if chosen['status']!='COMPLETE':
            raise RuntimeError('previous backup is not verified')
        target = restore_verified(chosen)
        strategy = 'new-isolated-volumes'
    compose(source,'stop','web',*writer_services(source),'db')
    private_json(STATE/'pending.json',target)
    start(target)
    stop_dispatch(target)
    smoke(target)
    private_json(STATE/'previous.json',source)
    private_json(STATE/'current.json',target)
    pending.unlink()
    private_json(STATE/'evidence'/f'rollback-{target["id"]}.json',{'status':'PASS','strategy':strategy,
                 'before':source,'after':target,'checkpoint':str(checkpoint),'dispatch':'paused','automatic_replay':False})
    print(json.dumps({'rollback':'PASS','strategy':strategy,'dispatch':'paused','failed_volumes_retained':source['volumes']}))
