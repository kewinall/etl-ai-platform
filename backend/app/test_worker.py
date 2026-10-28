"""P1 bounded synthetic worker; never invokes models, Hop or external writes."""
import argparse
import time
from uuid import uuid4

from app.queue import claim, worker_update


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kind',choices=['AI','HOP'],required=True)
    parser.add_argument('--duration',type=int,default=20)
    args = parser.parse_args()
    if not 0 <= args.duration <= 300:
        parser.error('duration must be 0..300 seconds')
    worker = uuid4()
    task = claim(args.kind,worker)
    if task is None:
        print('no eligible controlled test work')
        return
    deadline = time.monotonic()+args.duration
    while time.monotonic() < deadline:
        time.sleep(min(10,deadline-time.monotonic()))
        worker_update(task['id'],worker,task['epoch'],task['lease_token'])
    worker_update(task['id'],worker,task['epoch'],task['lease_token'],finish=True)
    print('controlled test complete; no external writes')


if __name__ == '__main__':
    main()
