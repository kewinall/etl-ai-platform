"""Exercise the pinned CONNECT allowlist without credentials or public ports."""
import subprocess
import sys
import time
import uuid


def run(*args):
    result=subprocess.run(args,capture_output=True,text=True,check=False)
    if result.returncode:
        raise RuntimeError(f'proxy policy drill failed: {result.stderr[-1200:]}')
    return result.stdout.strip()


def main(proxy_image,client_image):
    suffix=uuid.uuid4().hex[:12]
    network='etl-ai-p3-proxy-test-'+suffix
    server='etl-ai-p3-proxy-test-'+suffix
    run('docker','network','create','--internal','--label','etl-ai.owner=p3-proxy-test',network)
    try:
        run('docker','run','-d','--name',server,'--network',network,
            '--network-alias','ai-proxy','--add-host','chatgpt.com:127.0.0.1',
            '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true',
            '--user','10001:10001',
            '--tmpfs','/tmp:rw,nosuid,nodev,size=16m,uid=10001,gid=10001',proxy_image)
        time.sleep(1)
        assert run('docker','inspect',server,'--format','{{.State.Running}}')=='true'
        cases=[('GET http://chatgpt.com/ HTTP/1.1','chatgpt.com',403),
               ('CONNECT example.com:443 HTTP/1.1','example.com:443',403),
               ('CONNECT chatgpt.com:80 HTTP/1.1','chatgpt.com:80',403),
               ('CONNECT 127.0.0.1:443 HTTP/1.1','127.0.0.1:443',403),
               ('CONNECT chatgpt.com:443 HTTP/1.1','chatgpt.com:443',403)]
        for request,host,expected in cases:
            client_code=(
                'import socket; '
                's=socket.create_connection(("ai-proxy",3128),timeout=5); '
                f's.sendall({(request+chr(13)+chr(10)+"Host: "+host+chr(13)+chr(10)+chr(13)+chr(10)).encode()!r}); '
                'status=s.recv(4096).split(b"\\r\\n",1)[0]; '
                f'assert b" {expected} " in status,status; s.close()'
            )
            run('docker','run','--rm','--network',network,'--read-only',
                '--cap-drop','ALL','--security-opt','no-new-privileges:true',
                client_image,'python','-c',client_code)
        print('proxy denies non-TLS, non-OpenAI, literals and rebinding PASS')
    finally:
        subprocess.run(['docker','rm','-f',server],capture_output=True,check=False)
        subprocess.run(['docker','network','rm',network],capture_output=True,check=False)


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('usage: test_proxy_policy.py PROXY_IMAGE CLIENT_IMAGE')
    main(sys.argv[1],sys.argv[2])
