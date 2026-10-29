"""Bound and reap the sample evaluator before returning any receipt."""
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from app.contracts import canonical, digest


def evaluator_digest():
    root=Path(__file__).resolve().parent
    files=['evaluation_runner.py','evaluation_child.py','evaluation_suite.py','design_evaluation.py',
           'design_contract.py','testset_contract.py','source_contracts.py','source_types.py','parser_limits.py','contracts.py']
    packages={}
    for name in ('pydantic','pydantic_core','tzdata'):
        try: packages[name]=version(name)
        except PackageNotFoundError: packages[name]='absent'
    zones=Path('/usr/share/zoneinfo/tzdata.zi')
    return digest({'files':{name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in files},
                   'python':sys.version,'packages':packages,
                   'system_tzdata':hashlib.sha256(zones.read_bytes()).hexdigest() if zones.is_file() else None})


def run_evaluation(payload,scratch,timeout=30):
    try: raw=canonical(payload)
    except (UnicodeError,ValueError,TypeError,RecursionError):
        return {'completed':False,'code':'EVALUATION_INPUT_FAILED'}
    if len(raw)>4*1024**2: return {'completed':False,'code':'EVALUATION_INPUT_LIMIT'}
    Path(scratch).mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(prefix='evaluation-',dir=scratch) as directory:
        directory=Path(directory).resolve(); config=directory/'input.json'; output=directory/'output.json'
        config.write_bytes(raw)
        env={'PATH':os.environ.get('PATH',''),'PYTHONPATH':str(Path(__file__).resolve().parent.parent),
             'PYTHONDONTWRITEBYTECODE':'1','LANG':'C.UTF-8','TMPDIR':str(directory)}
        process=subprocess.Popen([sys.executable,'-m','app.evaluation_child',str(config),str(output),str(os.getpid())],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            env=env,cwd=directory,start_new_session=True,close_fds=True)
        try:
            try: process.wait(timeout=timeout)
            except subprocess.TimeoutExpired: return {'completed':False,'code':'EVALUATION_TIMEOUT'}
            if process.returncode!=0 or not output.is_file():
                return {'completed':False,'code':'EVALUATION_PROCESS_FAILED'}
            if output.stat().st_size>2*1024**2: return {'completed':False,'code':'EVALUATION_RESULT_LIMIT'}
            result=json.loads(output.read_text())
            if not isinstance(result,dict) or type(result.get('completed')) is not bool: raise ValueError('invalid result')
            if result['completed']:
                if result.get('input_digest')!=digest(payload): raise ValueError('unbound result')
                report=result['report']
                if report['status'] not in {'PASS','FAIL'} or report['sample_only'] is not True or report['execution_ready'] is not False:
                    raise ValueError('invalid scope')
                if any(r['status'] not in {'PASS','FAIL'} for r in report['cases']): raise ValueError('invalid verdict')
                if (report['status']=='PASS')!=all(r['status']=='PASS' for r in report['cases']): raise ValueError('invalid overall verdict')
                if [r['id'] for r in report['cases']]!=[c['id'] for c in payload['plan']['cases']]:
                    raise ValueError('incomplete cases')
            return result
        except (ValueError,KeyError,TypeError,OSError):
            return {'completed':False,'code':'EVALUATION_RESULT_INVALID'}
        finally:
            if process.poll() is None:
                try: os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError: pass
            process.wait()
