"""The model endpoint accepts only exact synthetic envelopes and dedicated ChatGPT login."""
import json
import socket
import threading
from pathlib import Path

import pytest
from app.ai_gateway import GatewayError
from app.ai_model_service import _disconnected, chatgpt_login, handle, serve
from app.ai_transport import ModelSocket
from app.contracts import digest
from test_ai_transport import request


def directories(tmp_path):
    home=tmp_path/'auth'
    work=tmp_path/'work'
    home.mkdir(mode=0o700)
    work.mkdir(mode=0o700)
    return home,work


def fake_codex(tmp_path, mode='ChatGPT', status_stream='stderr'):
    path=tmp_path/'fake-codex'
    script='''#!/usr/bin/env python3
import json,sys
args=sys.argv[1:]
if args==['login','status']:
    print('Logged in using __MODE__',file=sys.__STATUS_STREAM__)
    sys.exit(0)
assert args[0]=='exec'
value={'version':'p3-proposal-v1','summary':'合成候選','ambiguities':[],
       'questions':[],'proposed_rules':[],'unsupported':[],
       'evidence_refs':['requirements_text']}
with open(args[args.index('--output-last-message')+1],'w') as f: json.dump(value,f)
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':3,'output_tokens':2}}))
'''
    path.write_text(script.replace('__MODE__',mode).replace('__STATUS_STREAM__',status_stream),
                    encoding='utf-8')
    path.chmod(0o700)
    return str(path)


def server(tmp_path,home,work,executable):
    path=tmp_path/'s'
    listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)

    def serve():
        try:
            conn,_=listener.accept()
            with conn:
                handle(conn,model='fixed-test-model',codex_home=home,work_root=work,
                       executable=executable)
        finally:
            listener.close()

    thread=threading.Thread(target=serve)
    thread.start()
    return path,thread


def test_dedicated_model_service_returns_bound_candidate(tmp_path):
    home,work=directories(tmp_path)
    executable=fake_codex(tmp_path)
    assert chatgpt_login(executable,home,work)
    path,thread=server(tmp_path,home,work,executable)
    proposal,usage=ModelSocket(path).call(request(),'fixed-test-model',threading.Event())
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert proposal.summary=='合成候選'
    assert usage=={'input_tokens':3,'output_tokens':2}
    assert list(work.iterdir())==[]


def test_login_status_accepts_stdout_for_cli_compatibility(tmp_path):
    home,work=directories(tmp_path)
    assert chatgpt_login(fake_codex(tmp_path,status_stream='stdout'),home,work)


def test_api_key_login_is_rejected_without_invocation(tmp_path):
    home,work=directories(tmp_path)
    executable=fake_codex(tmp_path,'API key')
    assert not chatgpt_login(executable,home,work)
    path,thread=server(tmp_path,home,work,executable)
    with pytest.raises(GatewayError,match='MODEL_AUTH_REQUIRED'):
        ModelSocket(path).call(request(),'fixed-test-model',threading.Event())
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert list(work.iterdir())==[]


def test_login_status_receives_only_the_fixed_proxy(tmp_path,monkeypatch):
    home,work=directories(tmp_path)
    monkeypatch.setenv('ETL_AI_MODEL_PROXY','http://ai-proxy:3128')
    monkeypatch.setenv('HTTPS_PROXY','http://untrusted.invalid:3128')
    executable=tmp_path/'proxy-status'
    executable.write_text('''#!/usr/bin/env python3
import os,sys
assert sys.argv[1:]==['login','status']
assert set(os.environ)=={'PATH','HOME','CODEX_HOME','LANG','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY'}
assert os.environ['HTTP_PROXY']==os.environ['HTTPS_PROXY']==os.environ['ALL_PROXY']=='http://ai-proxy:3128'
print('Logged in using ChatGPT',file=sys.stderr)
''',encoding='utf-8')
    executable.chmod(0o700)
    assert chatgpt_login(str(executable),home,work)


def test_model_mismatch_never_runs_cli(tmp_path):
    home,work=directories(tmp_path)
    executable=fake_codex(tmp_path)
    path,thread=server(tmp_path,home,work,executable)
    snapshot=request().model_dump(mode='json')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.connect(str(path))
        client.sendall(json.dumps({'version':'p3-model-request-v1','model':'other',
                                   'input':snapshot,'input_digest':digest(snapshot)}).encode()+b'\n')
        payload=json.loads(client.recv(4096))
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert payload['code']=='MODEL_INPUT_INVALID'
    assert list(work.iterdir())==[]


def test_disconnect_detector_requires_closed_peer():
    left,right=socket.socketpair()
    with left,right:
        left.settimeout(1)
        assert not _disconnected(left)
        right.close()
        assert _disconnected(left)


def test_service_refuses_database_secret_and_public_socket_directory(tmp_path,monkeypatch):
    home,work=directories(tmp_path)
    executable=fake_codex(tmp_path)
    private_path=tmp_path/'socket'
    monkeypatch.setenv('ETL_AI_DATABASE_PASSWORD_FILE','/run/secrets/db_password')
    with pytest.raises(RuntimeError,match='environment forbidden'):
        serve(private_path,model='fixed-test-model',codex_home=home,
              work_root=work,executable=executable)
    monkeypatch.delenv('ETL_AI_DATABASE_PASSWORD_FILE')
    public=tmp_path/'public'
    public.mkdir(mode=0o755)
    with pytest.raises(RuntimeError,match='private model socket'):
        serve(public/'socket',model='fixed-test-model',codex_home=home,
              work_root=work,executable=executable)
    with pytest.raises(RuntimeError,match='private dedicated model directories'):
        serve(private_path,model='fixed-test-model',codex_home=Path.home()/'.codex',
              work_root=work,executable=executable)
