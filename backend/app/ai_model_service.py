"""Secret-free model endpoint. Only the separate controller may mount its socket."""
import json
import os
import re
import select
import socket
import stat
import subprocess
import time
from pathlib import Path

from app.ai_gateway import GatewayError, ProposalInput, proxy_environment, run_codex
from app.ai_transport import MAX_WIRE_BYTES
from app.contracts import canonical, digest

REQUEST_BYTES = 128_000
READ_SECONDS = 10
USAGE_KEYS = frozenset({'input_tokens','cached_input_tokens','output_tokens','total_tokens'})


def chatgpt_login(executable, home, work_root):
    env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(work_root),
         'CODEX_HOME':str(home),'LANG':'C.UTF-8',**proxy_environment()}
    try:
        status=subprocess.run([executable,'login','status'],cwd=work_root,env=env,
                              capture_output=True,timeout=10,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return False
    return status.returncode==0 and any(
        b'logged in using chatgpt' in stream.lower()
        for stream in (status.stdout,status.stderr)
    )


def private_paths(home, work_root):
    if (not home.is_absolute() or not work_root.is_absolute()
            or home.is_symlink() or work_root.is_symlink()
            or home.resolve()!=home or work_root.resolve()!=work_root):
        return False
    if home==work_root or home==(Path.home()/'.codex').resolve():
        return False
    return all(path.is_dir() and path.stat().st_uid==os.geteuid()
               and not stat.S_IMODE(path.stat().st_mode)&0o077
               for path in (home,work_root))


def _read(conn):
    conn.settimeout(1)
    deadline=time.monotonic()+READ_SECONDS
    body=bytearray()
    while time.monotonic()<deadline:
        try:
            chunk=conn.recv(65536)
        except TimeoutError:
            continue
        if not chunk:
            raise ValueError('model request disconnected')
        body.extend(chunk)
        if len(body)>REQUEST_BYTES:
            raise ValueError('model request too large')
        if b'\n' in chunk:
            first,_,rest=bytes(body).partition(b'\n')
            if rest:
                raise ValueError('model request trailing bytes')
            return json.loads(first)
    raise ValueError('model request timeout')


def _disconnected(conn):
    try:
        if not select.select([conn],[],[],0)[0]:
            return False
        # No further request bytes are allowed after the one-line envelope.
        conn.recv(1,socket.MSG_PEEK|socket.MSG_DONTWAIT)
        return True
    except BlockingIOError:
        return False
    except OSError:
        return True


def _send(conn,payload):
    encoded=canonical(payload)+b'\n'
    if len(encoded)>MAX_WIRE_BYTES:
        raise ValueError('model response too large')
    try:
        conn.sendall(encoded)
    except OSError:
        # A disconnected controller retains the global queue slot.
        pass


def _usage(value):
    if not isinstance(value,dict):
        return None
    selected={key:count for key,count in value.items() if key in USAGE_KEYS}
    if any(type(count) is not int or count<0 or count>1_000_000_000
           for count in selected.values()):
        return None
    return selected or None


def handle(conn, *, model, codex_home, work_root, executable='codex'):
    fingerprint=None
    try:
        envelope=_read(conn)
        if (not isinstance(envelope,dict) or set(envelope)!={'version','model','input','input_digest'}
                or envelope['version']!='p3-model-request-v1' or envelope['model']!=model
                or not isinstance(envelope['input_digest'],str)):
            raise ValueError('invalid model request')
        request=ProposalInput.model_validate(envelope['input'])
        fingerprint=digest(request.model_dump(mode='json'))
        if fingerprint!=envelope['input_digest']:
            raise ValueError('input fingerprint mismatch')
    except (ValueError,KeyError,TypeError):
        _send(conn,{'version':'p3-model-response-v1','status':'error','reaped':True,
                    'input_digest':fingerprint,'code':'MODEL_INPUT_INVALID'})
        return
    if not private_paths(codex_home,work_root):
        _send(conn,{'version':'p3-model-response-v1','status':'error','reaped':True,
                    'input_digest':fingerprint,'code':'DEDICATED_CODEX_HOME_REQUIRED'})
        return
    if not chatgpt_login(executable,codex_home,work_root):
        _send(conn,{'version':'p3-model-response-v1','status':'error','reaped':True,
                    'input_digest':fingerprint,'code':'MODEL_AUTH_REQUIRED'})
        return
    try:
        proposal,usage=run_codex(request,model=model,codex_home=codex_home,
                                 work_root=work_root,executable=executable,
                                 cancelled=lambda:_disconnected(conn))
        payload={'version':'p3-model-response-v1','status':'ok','reaped':True,
                 'input_digest':fingerprint,'proposal':proposal.model_dump(mode='json'),
                 'usage':_usage(usage)}
        if len(canonical(payload))+1>MAX_WIRE_BYTES:
            raise GatewayError('MODEL_OUTPUT_LIMIT')
    except GatewayError as error:
        payload={'version':'p3-model-response-v1','status':'error',
                 'reaped':error.code!='MODEL_PROCESS_UNKNOWN','input_digest':fingerprint,
                 'code':error.code}
    except (OSError,ValueError):
        payload={'version':'p3-model-response-v1','status':'error','reaped':False,
                 'input_digest':fingerprint,'code':'MODEL_PROCESS_UNKNOWN'}
    _send(conn,payload)


def serve(path, *, model, codex_home, work_root, executable='codex'):
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,80}',model):
        raise RuntimeError('fixed model is required')
    if any(key.startswith('ETL_AI_DATABASE') or key in {'OPENAI_API_KEY','CODEX_API_KEY'}
           for key in os.environ):
        raise RuntimeError('database and API key environment forbidden in model service')
    proxy_environment()
    if not private_paths(codex_home,work_root):
        raise RuntimeError('private dedicated model directories required')
    if not chatgpt_login(executable,codex_home,work_root):
        raise RuntimeError('dedicated ChatGPT login is required')
    parent=path.parent
    if (not path.is_absolute() or path.is_symlink() or parent.is_symlink()
            or not parent.is_dir() or parent.stat().st_uid!=os.geteuid()
            or stat.S_IMODE(parent.stat().st_mode)&0o077):
        raise RuntimeError('private model socket directory required')
    if path.exists():
        if not path.is_socket() or path.stat().st_uid!=os.geteuid():
            raise RuntimeError('unsafe existing model socket path')
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as probe:
            try:
                probe.settimeout(1)
                probe.connect(str(path))
            except ConnectionRefusedError:
                path.unlink()
            else:
                raise RuntimeError('model service already running')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        os.chmod(path,0o600)
        listener.listen(1)
        while True:
            conn,_=listener.accept()
            with conn:
                handle(conn,model=model,codex_home=codex_home,work_root=work_root,
                       executable=executable)


def main():
    path=Path(os.environ.get('ETL_AI_MODEL_SOCKET','/run/etl-ai-model/model.sock'))
    home=Path(os.environ.get('CODEX_HOME','/var/lib/etl-ai-model/codex-home'))
    root=Path(os.environ.get('ETL_AI_MODEL_WORK','/var/lib/etl-ai-model/work'))
    model=os.environ.get('ETL_AI_MODEL','')
    if os.environ.get('ETL_AI_WAIT_FOR_LOGIN')=='1':
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,80}',model):
            raise RuntimeError('fixed model is required')
        if not private_paths(home,root):
            raise RuntimeError('private dedicated model directories required')
        while not chatgpt_login('codex',home,root):
            # Keep the container observable without creating a socket or
            # accepting work before its dedicated subscription login exists.
            time.sleep(5)
    serve(path,model=model,codex_home=home,work_root=root)


if __name__=='__main__':
    main()
