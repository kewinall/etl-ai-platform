"""Bounded local operator entrypoints for the etl-ai-trial Compose project."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT/'.state'
PROJECT = 'etl-ai-trial'
ORIGIN = 'http://192.168.88.150:18443'
VOLUME_RE = re.compile(r'^etl-ai-trial-(pgdata|artifacts|parser_scratch|model_auth|model_socket)-[a-z0-9-]+$')


def run(args, *, input=None, stdout=None, env=None):
    result = subprocess.run(args,cwd=ROOT,input=input,stdout=stdout or subprocess.PIPE,
                            stderr=subprocess.PIPE,env=env,check=True)
    return result.stdout.decode().strip() if result.stdout is not None else ''


def private_json(path,value):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp = path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    fd = os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as file:
        json.dump(value,file,sort_keys=True,indent=2)
        file.flush(); os.fsync(file.fileno())
    os.replace(temp,path)


def load(path):
    return json.loads(path.read_text())


def now():
    return datetime.now(UTC).isoformat()


def resource_gate(additional_gib):
    env = dict(os.environ,ETL_AI_ADDITIONAL_MEMORY_GIB=str(additional_gib))
    print(run([sys.executable,'scripts/preflight.py'],env=env))


def upgrade_memory_gib(previous, release):
    """Reserve only newly added services plus a fixed upgrade margin."""
    before = set(previous['release']['config']['services']) if previous else set()
    after = set(release['config']['services'])
    return ((1 if previous else 4)
            + (2 if 'parser' in after-before else 0)
            + (3 if 'ai-model' in after-before else 0)
            + (0.5 if 'ai-proxy' in after-before else 0))


def image_id(image):
    return run(['docker','image','inspect',image,'--format','{{.Id}}'])


def validate_release(release):
    if not re.fullmatch('[0-9a-f]{40}',release['commit']) or release['project_id']!=2 or release['ci_status']!='success':
        raise RuntimeError('invalid release identity or CI gate')
    services = release.get('config',{}).get('services',{})
    expected_images = ({'api','web','db'}
                       | ({'model'} if 'ai-model' in services else set())
                       | ({'proxy'} if 'ai-proxy' in services else set()))
    if set(release['images'])!=expected_images:
        raise RuntimeError('release images incomplete')
    for value in release['images'].values():
        if not re.fullmatch(r'sha256:[0-9a-f]{64}',value) or image_id(value)!=value:
            raise RuntimeError('fixed release image unavailable')


def validate_ci_result(result, commit):
    expected = {'verify-ci-commit','secret-check','frontend-check','backend-test','image-build'}
    jobs = result['jobs']
    current = [job for job in jobs if job.get('retried') is False]
    if (result['project_id'] != 2 or result['sha'] != commit
            or result['status'] != 'success'
            or len(current) != len(expected)
            or {job['name'] for job in current} != expected
            or any(job['status'] != 'success' for job in current)
            or any(type(job.get('retried')) is not bool for job in jobs)):
        raise RuntimeError('same-commit GitLab CI gate not passed')


def register_release(commit,pipeline):
    if not re.fullmatch('[0-9a-f]{40}',commit):
        raise RuntimeError('full commit SHA required')
    code = f'p=Ci::Pipeline.find({int(pipeline)}); puts({{project_id:p.project_id,sha:p.sha,status:p.status,jobs:p.builds.map{{|b| {{name:b.name,status:b.status,retried:b.retried?}}}}}}.to_json)'
    result = json.loads(run(['docker','exec','gitlab-lab','gitlab-rails','runner',code]).splitlines()[-1])
    validate_ci_result(result, commit)
    source = run(['git','show',commit+':compose.yaml'])
    config = json.loads(run(['docker','compose','--project-directory',str(ROOT),'-p',PROJECT,'-f','-','config','--format','json'],input=source.encode()))
    if set(config['services']) not in ({'db','api','outbox','web'},
                                     {'db','api','outbox','parser','web'},
                                     {'db','api','outbox','parser','ai-controller','ai-model','web'},
                                     {'db','api','outbox','parser','ai-controller','ai-model','ai-proxy','web'}):
        raise RuntimeError('unexpected platform services')
    image_names = ['api','web','db']
    if 'ai-model' in config['services']:
        image_names.append('model')
    if 'ai-proxy' in config['services']:
        image_names.append('proxy')
    images = {s:image_id(f'etl-ai-{s}:{commit}') for s in image_names}
    protocol = run(['docker','run','--rm','--network','none',images['api'],'python','-c',
                    'from app.ops_contract import OPERATIONS_VERSION; print(OPERATIONS_VERSION)'])
    if protocol!='1':
        raise RuntimeError('release lacks supported operations contract')
    files = run(['git','ls-tree','-r','--name-only',commit,'backend/app/migrations']).splitlines()
    schema = {Path(p).name:hashlib.sha256(subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)).hexdigest() for p in files if p.endswith('.sql')}
    for service,value in config['services'].items():
        value.pop('build',None)
        image_key = ('api' if service in {'outbox','parser','ai-controller'}
                     else 'model' if service=='ai-model' else 'proxy' if service=='ai-proxy' else service)
        value['image'] = images[image_key]
        value['pull_policy'] = 'never'
        if service in {'api','outbox','parser','ai-controller'}:
            value.setdefault('environment',{})['ETL_AI_RELEASE_COMMIT'] = commit
    release = {'commit':commit,'project_id':2,'pipeline':pipeline,'ci_status':'success','verified_at':now(),
               'images':images,'schema':schema,'config':config}
    validate_release(release)
    path = STATE/'releases'/f'{commit}.json'
    if path.exists() and load(path)['images']!=images:
        raise RuntimeError('release already registered with different image IDs')
    private_json(path,release)
    print(f'release registered: {path}')


def secret_copies(release,source=None,destination=None):
    source = source or ROOT/'.secrets'
    source.mkdir(exist_ok=True,mode=0o700)
    os.chmod(source,0o700)
    destination = destination or STATE/'runtime-secrets'
    destination.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(destination,0o700)
    for name in ('db_password','identity_key'):
        path = source/name
        if not path.exists():
            fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as file:
                file.write(secrets.token_urlsafe(48).encode() if name=='db_password' else secrets.token_bytes(32))
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise RuntimeError('canonical secret must be private regular file')
        # Atomic replacement in a private directory preserves existing mounted
        # inodes until service recreation. Never make secret files world-readable.
        target = destination/name
        temp = destination/(name+'.tmp')
        fd = os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as file:
            file.write(path.read_bytes()); file.flush(); os.fsync(file.fileno())
        os.replace(temp,target)
    run(['docker','run','--rm','--network','none','--user','0:0','--entrypoint','sh',
         '-v',f'{destination}:/secrets:z',release['images']['api'],'-c',
         'chown 10001:10001 /secrets/db_password /secrets/identity_key && chmod 0400 /secrets/db_password /secrets/identity_key'])
    for name in ('db_password','identity_key'):
        stat = (destination/name).stat()
        if stat.st_uid!=10001 or stat.st_mode & 0o777 != 0o400:
            raise RuntimeError('runtime secret ownership verification failed')
    return destination


def create_volume(name):
    if not VOLUME_RE.fullmatch(name):
        raise RuntimeError('volume outside etl-ai-trial scope')
    exists = subprocess.run(['docker','volume','inspect',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
    if exists.returncode==0:
        raise RuntimeError('refuse to overwrite an existing volume')
    run(['docker','volume','create','--label',f'com.docker.compose.project={PROJECT}','--label','etl-ai.owner=trial-ops',name])


def check_volume(name):
    if not VOLUME_RE.fullmatch(name):
        raise RuntimeError('volume outside etl-ai-trial scope')
    labels = json.loads(run(['docker','volume','inspect',name]))[0].get('Labels') or {}
    if labels.get('etl-ai.owner')!='trial-ops' or labels.get('com.docker.compose.project')!=PROJECT:
        raise RuntimeError('volume ownership labels do not match')


def make_record(release,volumes=None,secret_dir=None):
    identifier = datetime.now(UTC).strftime('%Y%m%d%H%M%S')+'-'+uuid4().hex[:8]
    volumes = dict(volumes or {})
    volumes = {key:value for key,value in volumes.items() if key in release['config']['volumes']}
    for key in release['config']['volumes']:
        if key not in volumes:
            volumes[key]=f'{PROJECT}-{key}-{identifier}'
            create_volume(volumes[key])
    for name in volumes.values():
        check_volume(name)
    config = json.loads(json.dumps(release['config']))
    for key,name in volumes.items():
        config['volumes'][key] = {'name':name,'external':True}
    secret_dir = Path(secret_dir or STATE/'runtime-secrets').resolve()
    if not secret_dir.is_relative_to(STATE.resolve()):
        raise RuntimeError('runtime secrets outside private state')
    for key in ('db_password','identity_key'):
        config['secrets'][key] = {'file':str(secret_dir/key)}
    config_path = STATE/'deployments'/f'{identifier}.compose.json'
    private_json(config_path,config)
    return {'id':identifier,'created_at':now(),'release':release,'volumes':volumes,'config_path':str(config_path),'secret_dir':str(secret_dir)}


def compose(record,*args):
    for name in record['volumes'].values():
        check_volume(name)
    path = Path(record['config_path']).resolve()
    if not path.is_relative_to((STATE/'deployments').resolve()):
        raise RuntimeError('compose config outside deployment store')
    return run(['docker','compose','-p',PROJECT,'-f',str(path),*args])


def app_command(record,action):
    output = compose(record,'run','--rm','--no-deps','-T','api','python','-m','app.ops_contract',action)
    return json.loads(output.splitlines()[-1])


def current():
    return load(STATE/'current.json')


def wait_db(record):
    for _ in range(40):
        try:
            compose(record,'exec','-T','db','pg_isready','-h','127.0.0.1','-U','etl_ai','-d','etl_ai')
            return
        except subprocess.CalledProcessError:
            time.sleep(1)
    raise RuntimeError('database readiness timeout')


def platform_services(record):
    services=record['release'].get('config',{}).get('services')
    return ['db','api','outbox',*(['parser'] if services and 'parser' in services else []),
            *(['ai-proxy'] if services and 'ai-proxy' in services else []),
            *(['ai-model','ai-controller'] if services and 'ai-model' in services else []),'web']


def writer_services(record):
    return [s for s in platform_services(record) if s not in {'db','web'}]


def inspect_services(record):
    rows = []
    for service in platform_services(record):
        cid = compose(record,'ps','-q',service)
        if not cid:
            raise RuntimeError(f'{service} is not running')
        row = json.loads(run(['docker','inspect',cid]))[0]
        image_key = ('api' if service in {'outbox','parser','ai-controller'}
                     else 'model' if service=='ai-model' else 'proxy' if service=='ai-proxy' else service)
        expected = record['release']['images'][image_key]
        if row['Image']!=expected or not row['State']['Running']:
            raise RuntimeError('running container does not match fixed release')
        rows.append({'service':service,'container':cid,'image':row['Image']})
    return rows


def smoke(record):
    rows = inspect_services(record)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(40):
        try:
            with opener.open(ORIGIN+'/api/health/ready',timeout=3) as response:
                ready = json.load(response)
                if ready['status']=='ready' and ready['release_commit']==record['release']['commit']:
                    break
        except (OSError,ValueError):
            time.sleep(1)
    else:
        raise RuntimeError('LAN-origin readiness failed')
    try:
        opener.open(ORIGIN+'/api/projects',timeout=3)
    except urllib.error.HTTPError as error:
        if error.code!=401:
            raise RuntimeError('anonymous API denial incorrect') from error
    else:
        raise RuntimeError('anonymous API unexpectedly accessible')
    with opener.open(ORIGIN,timeout=3) as response:
        if 'ETL AI Platform' not in response.read().decode():
            raise RuntimeError('frontend entry missing')
    result = {'status':'PASS','observed_at':now(),'commit':record['release']['commit'],'services':rows,
              'readiness':app_command(record,'ready'),'anonymous_api':401}
    private_json(STATE/'evidence'/f'smoke-{record["id"]}.json',result)
    return result


def stop_dispatch(record):
    result = app_command(record,'pause')
    if result['active_or_unknown']:
        raise RuntimeError('dispatch paused; RUNNING/UNKNOWN tasks require reconciliation before maintenance')


def start(record):
    compose(record,'up','-d','--no-build','--pull','never','db')
    wait_db(record)
    compose(record,'run','--rm','--no-deps','-T','api','python','-m','app.migrate')
    if 'parser_scratch' in record['volumes']:
        run(['docker','run','--rm','--network','none','--user','0:0','--entrypoint','sh',
             '-v',record['volumes']['parser_scratch']+':/scratch',record['release']['images']['api'],
             '-c','chown 10001:10001 /scratch && chmod 0700 /scratch'])
    if 'ai-model' in record['release']['config']['services']:
        for key in ('model_auth','model_socket'):
            run(['docker','run','--rm','--network','none','--user','0:0','--entrypoint','sh',
                 '-v',record['volumes'][key]+':/private',record['release']['images']['model'],
                 '-c','chown 10001:10001 /private && chmod 0700 /private'])
    compose(record,'up','-d','--no-build','--pull','never',*writer_services(record),'web')


def deploy(release_path):
    if (STATE/'pending.json').exists():
        raise RuntimeError('unfinished deployment retained; inspect pending.json and recover explicitly')
    release = load(release_path)
    validate_release(release)
    previous = current() if (STATE/'current.json').exists() else None
    resource_gate(upgrade_memory_gib(previous,release))
    secret_dir = previous['secret_dir'] if previous else secret_copies(release)
    if previous:
        from trial_recovery import backup_verify
        previous['backup_record'] = str(backup_verify(previous))
        stop_dispatch(previous)
        compose(previous,'stop',*writer_services(previous),'web')
    record = make_record(release,previous['volumes'] if previous else None,secret_dir)
    private_json(STATE/'pending.json',record)
    run(['docker','run','--rm','--network','none','--user','0:0','--entrypoint','sh',
         '-v',record['volumes']['artifacts']+':/artifacts',release['images']['api'],
         '-c','chown 10001:10001 /artifacts && chmod 0700 /artifacts'])
    start(record)
    smoke(record)
    if previous:
        private_json(STATE/'previous.json',previous)
    private_json(STATE/'current.json',record)
    (STATE/'pending.json').unlink()
    print(json.dumps({'deployed':record['release']['commit'],'id':record['id'],'dispatch':'paused after upgrades; never auto replay'}))


def bootstrap(record):
    destination = ROOT/'.secrets'/'first-admin-activation.txt'
    if destination.exists():
        raise RuntimeError('private activation file already exists; refusing replacement')
    temporary = '/tmp/first-admin-'+uuid4().hex+'.txt'
    compose(record,'exec','-T','api','python','-m','app.bootstrap','--output',temporary)
    container = compose(record,'ps','-q','api')
    # Docker's archive/cp endpoint may not see files in a container tmpfs.
    # Stream exec stdout directly into an already-private file, never logs.
    fd = os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as output:
        run(['docker','exec',container,'cat',temporary],stdout=output)
        output.flush(); os.fsync(output.fileno())
    compose(record,'exec','-T','api','python','-c','from pathlib import Path; import sys; Path(sys.argv[1]).unlink()',temporary)
    print(f'first-admin activation URL saved privately: {destination}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['register','deploy','smoke','backup','rollback','bootstrap','resume'])
    parser.add_argument('--commit')
    parser.add_argument('--pipeline',type=int)
    parser.add_argument('--release',type=Path)
    parser.add_argument('--backup',type=Path)
    args = parser.parse_args()
    STATE.mkdir(exist_ok=True,mode=0o700)
    os.chmod(STATE,0o700)
    with (STATE/'operations.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.action=='register':
            if not args.commit or args.pipeline is None:
                parser.error('register needs --commit and --pipeline')
            register_release(args.commit,args.pipeline)
        elif args.action=='deploy':
            if not args.release:
                parser.error('deploy needs --release')
            deploy(args.release)
        elif args.action=='smoke':
            print(json.dumps(smoke(current())))
        elif args.action=='bootstrap':
            bootstrap(current())
        elif args.action=='resume':
            resource_gate(0)
            record = current()
            smoke(record)
            result = app_command(record,'resume')
            private_json(STATE/'evidence'/f'resume-{record["id"]}.json',{'observed_at':now(),**result})
            print(json.dumps(result))
        else:
            from trial_recovery import backup_verify, rollback
            if args.action=='backup':
                backup_verify(current())
            else:
                rollback(args.backup)


if __name__=='__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        print('operation failed; original volumes and pending evidence retained',file=sys.stderr)
        print(error.stderr.decode()[-3000:] if error.stderr else '',file=sys.stderr)
        raise SystemExit(1) from None
