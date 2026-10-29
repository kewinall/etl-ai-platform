"""Bounded Unix-socket transport; the model process receives no database secret."""
import json
import re
import socket
import time
from pathlib import Path

from app.ai_gateway import GatewayError, Proposal, ProposalInput, build_prompt
from app.contracts import canonical, digest

MAX_WIRE_BYTES = 1_100_000
WIRE_SECONDS = 620


class TransportUncertain(RuntimeError):
    """The model process may still be alive; keep the queue's global slot."""


class ModelSocket:
    def __init__(self, path: Path):
        self.path = Path(path)

    def ready(self):
        path = self.path
        return (path.is_absolute() and not path.is_symlink() and path.exists()
                and path.resolve()==path and path.is_socket())

    def call(self, request: ProposalInput, model: str, cancel_event):
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', model):
            raise GatewayError('MODEL_NOT_CONFIGURED')
        build_prompt(request)
        snapshot=request.model_dump(mode='json')
        fingerprint=digest(snapshot)
        body = {'version':'p3-model-request-v1','model':model,
                'input':snapshot,'input_digest':fingerprint}
        encoded = canonical(body)+b'\n'
        if len(encoded)>128_000:
            raise GatewayError('MODEL_INPUT_TOO_LARGE')
        deadline = time.monotonic()+WIRE_SECONDS
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as stream:
                stream.settimeout(1)
                stream.connect(str(self.path))
                stream.sendall(encoded)
                response = bytearray()
                while True:
                    if cancel_event.is_set() or time.monotonic()>=deadline:
                        raise TransportUncertain('model call cancelled or timed out')
                    try:
                        chunk=stream.recv(65536)
                    except TimeoutError:
                        continue
                    if not chunk:
                        raise TransportUncertain('model service closed without a receipt')
                    response.extend(chunk)
                    if len(response)>MAX_WIRE_BYTES:
                        raise TransportUncertain('model response exceeded wire limit')
                    if b'\n' in chunk:
                        break
        except (OSError,ValueError) as error:
            raise TransportUncertain('model transport status unknown') from error
        first,_,rest=bytes(response).partition(b'\n')
        if rest:
            raise TransportUncertain('model response has trailing bytes')
        try:
            payload=json.loads(first)
            if not isinstance(payload,dict) or payload.get('version')!='p3-model-response-v1':
                raise ValueError('invalid response version')
            if payload.get('input_digest')!=fingerprint:
                raise TransportUncertain('model receipt input mismatch')
            if payload.get('status')=='error':
                if payload.get('reaped') is not True or not isinstance(payload.get('code'),str):
                    raise TransportUncertain('model process status unconfirmed')
                raise GatewayError(payload['code'])
            if payload.get('status')!='ok' or payload.get('reaped') is not True:
                raise TransportUncertain('model process status unconfirmed')
            return Proposal.model_validate(payload['proposal']),payload.get('usage')
        except (ValueError,KeyError,TypeError) as error:
            raise TransportUncertain('model response invalid') from error
