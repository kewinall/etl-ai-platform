"""Supervise one isolated parser, kill/reap before releasing its local slot."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HEARTBEAT_SECONDS=10


def run_parse(original,contract,digest,size,scratch,heartbeat=lambda:True,timeout=900,mode='validate'):
    if mode not in {'validate','discover'}:
        raise ValueError('invalid parser mode')
    Path(scratch).mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(prefix='parse-',dir=scratch) as directory:
        directory=Path(directory).resolve()
        config=directory/'input.json'; output=directory/'result.json'
        raw=json.dumps({'original':str(Path(original).resolve()),'contract':contract,'digest':digest,
                        'bytes':size,'mode':mode},ensure_ascii=False,separators=(',',':')).encode()
        if len(raw)>32*1024**2:
            return {'valid':False,'code':'PARSER_CONFIG_LIMIT'}
        config.write_bytes(raw)
        env={'PATH':os.environ.get('PATH',''),'PYTHONPATH':str(Path(__file__).resolve().parent.parent),
             'PYTHONDONTWRITEBYTECODE':'1','PYTHONUNBUFFERED':'1','TMPDIR':str(directory),'LANG':'C.UTF-8'}
        process=subprocess.Popen([sys.executable,'-m','app.parse_child',str(config),str(output)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            env=env,cwd=directory,start_new_session=True,close_fds=True)
        started=time.monotonic(); next_heartbeat=started+HEARTBEAT_SECONDS
        try:
            while process.poll() is None:
                now=time.monotonic()
                if now-started>=timeout:
                    return {'valid':False,'code':'PARSER_TIMEOUT'}
                if now>=next_heartbeat:
                    if not heartbeat():
                        return {'valid':False,'code':'PARSER_LEASE_LOST'}
                    next_heartbeat=now+HEARTBEAT_SECONDS
                time.sleep(min(0.1,max(0.001,timeout-(now-started))))
            if process.returncode!=0 or not output.is_file():
                return {'valid':False,'code':'PARSER_PROCESS_FAILED'}
            if output.stat().st_size>2*1024**2:
                return {'valid':False,'code':'PARSER_RESULT_LIMIT'}
            result=json.loads(output.read_text())
            if not isinstance(result,dict) or type(result.get('valid')) is not bool:
                raise ValueError('invalid result')
            if result['valid'] and (result['result']['digest']!=digest or result['result']['bytes']!=size):
                raise ValueError('unbound result')
            return result
        except (ValueError,KeyError,OSError):
            return {'valid':False,'code':'PARSER_RESULT_INVALID'}
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait()
