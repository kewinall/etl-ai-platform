"""Single-use sample evaluator: no DB credentials, network, or arbitrary code."""
import ctypes
import json
import os
import resource
import signal
import sys
from pathlib import Path

from app.contracts import DomainError, canonical, digest
from app.evaluation_suite import run_suite
from app.parser_limits import restrict


def main():
    # Kill the child if its supervising API process dies, including startup races.
    if ctypes.CDLL(None).prctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=int(sys.argv[3]):
        raise RuntimeError('parent supervision unavailable')
    config=Path(sys.argv[1]); output=Path(sys.argv[2])
    if config.stat().st_size>4*1024**2: raise RuntimeError('configuration too large')
    payload=json.loads(config.read_text())
    response={'completed':False,'code':'EVALUATION_CONTEXT_INVALID'}
    if any(key.startswith('ETL_AI_') for key in os.environ):
        output.write_bytes(canonical(response)); return
    try:
        isolation=restrict(config,config.parent)
        resource.setrlimit(resource.RLIMIT_AS,(512*1024**2,512*1024**2))
        resource.setrlimit(resource.RLIMIT_CPU,(20,21))
        resource.setrlimit(resource.RLIMIT_FSIZE,(2*1024**2,2*1024**2))
        isolation.update(address_space_mib=512,cpu_seconds=20)
    except (RuntimeError,OSError,ValueError):
        output.write_bytes(canonical({'completed':False,'code':'EVALUATION_ISOLATION_UNAVAILABLE'})); return
    try:
        report=run_suite(payload)
        response={'completed':True,'input_digest':digest(payload),'report':report,'isolation':isolation}
    except DomainError as error:
        response={'completed':False,'code':error.code,'isolation':isolation}
    except MemoryError:
        response={'completed':False,'code':'EVALUATION_MEMORY_LIMIT','isolation':isolation}
    except (OSError,ValueError,TypeError,RecursionError):
        response={'completed':False,'code':'EVALUATION_INPUT_FAILED','isolation':isolation}
    raw=canonical(response)
    if len(raw)>2*1024**2: raw=canonical({'completed':False,'code':'EVALUATION_RESULT_LIMIT'})
    output.write_bytes(raw)


if __name__=='__main__': main()
