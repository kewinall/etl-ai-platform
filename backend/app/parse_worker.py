"""Trusted controller; parsing happens only in the restricted child process."""
import argparse
import os
import shutil
import time
from pathlib import Path
from uuid import uuid4

import psycopg

from app import parser_dispatch, source_intakes, uploads
from app.contracts import DomainError
from app.parse_runner import run_parse


def run_once(worker_id,scratch):
    claim=parser_dispatch.claim(worker_id)
    if not claim:
        return False
    attempt=claim['attempt']; upload=claim['upload']
    try:
        if claim['precheck_error']:
            result={'valid':False,'code':claim['precheck_error']}
        else:
            root=Path(scratch)
            root.mkdir(parents=True,exist_ok=True,mode=0o700)
            if any(root.iterdir()):
                result={'valid':False,'code':'PARSER_SCRATCH_RETAINED'}
            elif shutil.disk_usage(root).free<8*1024**3:
                result={'valid':False,'code':'PARSER_SCRATCH_SPACE'}
            else:
                source_path=(source_intakes.path if claim['mode']=='discover' else uploads.path)
                result=run_parse(source_path(upload,upload['original_id']),claim['contract'],
                    upload['expected_digest'],upload['expected_bytes'],root,
                    heartbeat=lambda:parser_dispatch.heartbeat(attempt),mode=claim['mode'])
    except (OSError,RuntimeError,psycopg.Error):
        result={'valid':False,'code':'PARSER_WORKER_FAILED'}
    try:
        parser_dispatch.finish(attempt,result)
    except DomainError as error:
        if error.code!='PARSER_STALE_LEASE':
            raise
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    worker_id=uuid4()
    scratch=os.environ.get('ETL_AI_PARSER_SCRATCH','/var/lib/etl-ai/parser-scratch')
    while True:
        try:
            worked=run_once(worker_id,scratch)
        except psycopg.Error:
            # Persistent lease remains RUNNING/UNKNOWN; never release on DB loss.
            worked=False
        if args.once:
            break
        if not worked:
            time.sleep(1)


if __name__=='__main__':
    main()
