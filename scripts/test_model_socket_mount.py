"""Exercise the real container UID and read-only Unix-socket mount without a model call."""
import subprocess
import sys
import time
import uuid


def run(*args):
    result=subprocess.run(args,capture_output=True,text=True,check=False)
    if result.returncode:
        raise RuntimeError(f'container boundary check failed: {result.stderr[-1200:]}')
    return result.stdout.strip()


def main(model_image,api_image):
    suffix=uuid.uuid4().hex[:12]
    volume='etl-ai-p3-socket-test-'+suffix
    wait_socket='etl-ai-p3-wait-socket-test-'+suffix
    auth='etl-ai-p3-auth-test-'+suffix
    server='etl-ai-p3-socket-test-'+suffix
    waiting='etl-ai-p3-login-test-'+suffix
    run('docker','volume','create','--label','etl-ai.owner=p3-socket-test',volume)
    run('docker','volume','create','--label','etl-ai.owner=p3-socket-test',wait_socket)
    run('docker','volume','create','--label','etl-ai.owner=p3-socket-test',auth)
    try:
        run('docker','run','--rm','--network','none','--user','0:0',
            '-v',volume+':/run/etl-ai-model','--entrypoint','sh',model_image,
            '-c','chown 10001:10001 /run/etl-ai-model && chmod 0700 /run/etl-ai-model')
        run('docker','run','--rm','--network','none','--user','0:0',
            '-v',wait_socket+':/run/etl-ai-model','--entrypoint','sh',model_image,
            '-c','chown 10001:10001 /run/etl-ai-model && chmod 0700 /run/etl-ai-model')
        run('docker','run','--rm','--network','none','--user','0:0',
            '-v',auth+':/var/lib/etl-ai-model/codex-home','--entrypoint','sh',model_image,
            '-c','chown 10001:10001 /var/lib/etl-ai-model/codex-home && chmod 0700 /var/lib/etl-ai-model/codex-home')
        server_code=(
            'import os,socket; '
            'p="/run/etl-ai-model/model.sock"; '
            's=socket.socket(socket.AF_UNIX); s.bind(p); os.chmod(p,0o600); s.listen(1); '
            'c,_=s.accept(); assert c.recv(4)==b"PING"; c.sendall(b"PONG"); c.close(); s.close()'
        )
        run('docker','run','-d','--name',server,'--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges:true',
            '--user','10001:10001','-v',volume+':/run/etl-ai-model',
            model_image,'python','-c',server_code)
        client_code=(
            'import socket,time; from pathlib import Path; '
            'from app.ai_transport import ModelSocket; '
            'p=Path("/run/etl-ai-model/model.sock"); '
            '[(time.sleep(.2)) for _ in range(50) if not ModelSocket(p).ready()]; '
            'assert ModelSocket(p).ready(); '
            's=socket.socket(socket.AF_UNIX); s.connect(str(p)); '
            's.sendall(b"PING"); assert s.recv(4)==b"PONG"; s.close()'
        )
        run('docker','run','--rm','--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges:true',
            '--user','10001:10001','-v',volume+':/run/etl-ai-model:ro',
            api_image,'python','-c',client_code)
        run('docker','run','-d','--name',waiting,'--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges:true',
            '--user','10001:10001','-v',wait_socket+':/run/etl-ai-model',
            '-v',auth+':/var/lib/etl-ai-model/codex-home',
            '--tmpfs','/var/lib/etl-ai-model/work:rw,nosuid,nodev,size=64m,mode=0700,uid=10001,gid=10001',
            '-e','ETL_AI_MODEL=gpt-6.1-sol','-e','ETL_AI_WAIT_FOR_LOGIN=1',model_image)
        time.sleep(2)
        assert run('docker','inspect',waiting,'--format','{{.State.Running}}')=='true'
        run('docker','exec',waiting,'python','-c',
            'from pathlib import Path; from app.ai_model_service import private_paths; '
            'assert private_paths(Path("/var/lib/etl-ai-model/codex-home"),'
            'Path("/var/lib/etl-ai-model/work")); '
            'assert not Path("/run/etl-ai-model/model.sock").exists()')
        print('private read-only controller socket mount PASS')
        print('unauthenticated model holds no socket PASS')
    finally:
        subprocess.run(['docker','rm','-f',server],capture_output=True,check=False)
        subprocess.run(['docker','rm','-f',waiting],capture_output=True,check=False)
        subprocess.run(['docker','volume','rm',volume],capture_output=True,check=False)
        subprocess.run(['docker','volume','rm',wait_socket],capture_output=True,check=False)
        subprocess.run(['docker','volume','rm',auth],capture_output=True,check=False)


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('usage: test_model_socket_mount.py MODEL_IMAGE API_IMAGE')
    main(sys.argv[1],sys.argv[2])
