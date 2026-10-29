"""Socket boundary requires a complete process receipt before releasing work."""
import json
import socket
import threading

import pytest
from app.ai_gateway import GatewayError, ProposalInput
from app.ai_transport import ModelSocket, TransportUncertain
from app.contracts import digest


def request():
    return ProposalInput(version='p3-proposal-input-v1',data_policy='SYNTHETIC',
                         revision_digest='a'*64,requirements_text='合成資料依區域計數。',
                         sources=[{'name':'synthetic','fields':[{'name':'region','type':'STRING'}]}])


def response():
    return {'version':'p3-model-response-v1','status':'ok','reaped':True,
            'input_digest':digest(request().model_dump(mode='json')),
            'proposal':{'version':'p3-proposal-v1','summary':'合成候選','ambiguities':[],
                        'questions':[],'proposed_rules':[],'unsupported':[],
                        'evidence_refs':['requirements_text']},'usage':None}


def server(tmp_path,payload):
    path=tmp_path/'model.sock'
    listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    seen=[]

    def serve():
        try:
            conn,_=listener.accept()
            with conn:
                body=b''
                while b'\n' not in body:
                    body+=conn.recv(65536)
                seen.append(json.loads(body))
                conn.sendall(json.dumps(payload).encode()+b'\n')
        finally:
            listener.close()

    thread=threading.Thread(target=serve)
    thread.start()
    return path,thread,seen


def test_socket_sends_only_validated_synthetic_snapshot(tmp_path):
    path,thread,seen=server(tmp_path,response())
    provider=ModelSocket(path)
    assert provider.ready()
    proposal,usage=provider.call(request(),'fixed-test-model',threading.Event())
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert proposal.summary=='合成候選' and usage is None
    assert seen[0]['version']=='p3-model-request-v1'
    assert seen[0]['input']['data_policy']=='SYNTHETIC'
    assert seen[0]['input_digest']==digest(seen[0]['input'])
    assert set(seen[0])=={'version','model','input','input_digest'}


@pytest.mark.parametrize(('reply','expected'),[
    ({'version':'p3-model-response-v1','status':'error','reaped':True,
      'input_digest':digest(request().model_dump(mode='json')),
      'code':'MODEL_TIMEOUT'},GatewayError),
    ({'version':'p3-model-response-v1','status':'error','reaped':False,
      'input_digest':digest(request().model_dump(mode='json')),
      'code':'MODEL_TIMEOUT'},TransportUncertain),
    ({'version':'p3-model-response-v1','status':'ok','reaped':False,
      'input_digest':digest(request().model_dump(mode='json')),
      'proposal':response()['proposal']},TransportUncertain),
])
def test_socket_needs_confirmed_process_receipt(tmp_path,reply,expected):
    path,thread,_=server(tmp_path,reply)
    with pytest.raises(expected):
        ModelSocket(path).call(request(),'fixed-test-model',threading.Event())
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_socket_rejects_invalid_location(tmp_path):
    assert not ModelSocket(tmp_path/'missing.sock').ready()
    target=tmp_path/'plain'
    target.write_text('not a socket')
    assert not ModelSocket(target).ready()
    link=tmp_path/'link.sock'
    link.symlink_to(target)
    assert not ModelSocket(link).ready()
