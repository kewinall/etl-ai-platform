"""DB-owning AI controller; model calls cross a credential-free socket boundary."""
import argparse
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

import psycopg

from app import ai_proposals, queue
from app.ai_gateway import GatewayError, ProposalInput
from app.ai_transport import ModelSocket, TransportUncertain
from app.contracts import DomainError

HEARTBEAT_SECONDS = 10


def run_once(provider, worker_id=None, heartbeat_seconds=HEARTBEAT_SECONDS):
    if not 0 < heartbeat_seconds <= HEARTBEAT_SECONDS:
        raise ValueError('heartbeat interval must be within policy')
    if not provider.ready():
        return False
    worker_id = worker_id or uuid4()
    task = queue.claim('AI',worker_id,'AI_PROPOSAL')
    if not task:
        return False
    token = task['lease_token']
    try:
        request=ProposalInput.model_validate(task['proposal_input'])
    except ValueError:
        ai_proposals.fail(task['id'],worker_id,task['epoch'],token,'MODEL_INPUT_INVALID')
        return True
    cancelled=threading.Event()
    stopped=threading.Event()
    lost=threading.Event()

    def heartbeat():
        while not stopped.wait(heartbeat_seconds):
            try:
                queue.worker_update(task['id'],worker_id,task['epoch'],token)
            except (DomainError,psycopg.Error):
                lost.set()
                cancelled.set()
                return

    watcher=threading.Thread(target=heartbeat,daemon=True)
    watcher.start()
    proposal = usage = failure = None
    try:
        proposal,usage=provider.call(request,task['model'],cancelled)
    except GatewayError as error:
        failure=error.code
    except TransportUncertain:
        lost.set()
    finally:
        stopped.set()
        watcher.join(timeout=HEARTBEAT_SECONDS+1)
    if lost.is_set() or watcher.is_alive():
        # No verified model receipt or lease; never free the global AI slot.
        return True
    try:
        if failure:
            if failure in ai_proposals.SAFE_FAILURES:
                ai_proposals.fail(task['id'],worker_id,task['epoch'],token,failure)
        else:
            ai_proposals.finish(task['id'],worker_id,task['epoch'],token,proposal,usage)
    except DomainError as error:
        if error.code not in {'WORKER_FENCED','AI_PROPOSAL_CANCELLED'}:
            raise
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    path=Path(os.environ.get('ETL_AI_MODEL_SOCKET','/run/etl-ai-model/model.sock'))
    if not path.is_absolute():
        parser.error('model socket path must be absolute')
    provider=ModelSocket(path)
    worker_id=uuid4()
    while True:
        try:
            worked=run_once(provider,worker_id)
        except psycopg.Error:
            worked=False
        if args.once:
            break
        if not worked:
            time.sleep(1)


if __name__=='__main__':
    main()
