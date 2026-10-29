import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from app.parse_runner import run_parse
from app.source_csv import inspect_csv
from app.source_types import SourceField
from test_source_xlsx import cell, row, xlsx


def test_child_csv_exact_values_and_no_credentials(tmp_path,monkeypatch):
    monkeypatch.setenv('ETL_AI_DATABASE_URL','must-not-pass-to-child')
    raw=b'id,amount\n001,10.25\n002,\\N\n'
    source=tmp_path/'original'; source.write_bytes(raw)
    contract={'name':'test','data_nature':'synthetic','format':'CSV','fields':[
        {'name':'id','type':'STRING'},{'name':'amount','type':'DECIMAL','precision':38,'scale':2}]}
    result=run_parse(source,contract,hashlib.sha256(raw).hexdigest(),len(raw),tmp_path/'scratch')
    assert result['valid'],result
    assert result['result']['preview']==[{'id':'001','amount':'10.25'},{'id':'002','amount':None}]
    assert result['isolation']['landlock_abi']>=3
    assert list((tmp_path/'scratch').iterdir())==[]
    bad=run_parse(source,contract,'0'*64,len(raw),tmp_path/'scratch')
    assert bad['code']=='UPLOAD_INTEGRITY'


def test_child_xlsx_sqlite_scratch_and_formula_rejection(tmp_path):
    raw=xlsx(row(1,cell('A1','0','s'))+row(2,cell('A2','1','s')),
             shared='<si><t>id</t></si><si><t>001</t></si>').getvalue()
    source=tmp_path/'original'; source.write_bytes(raw)
    contract={'name':'test','data_nature':'synthetic','format':'XLSX','fields':[{'name':'id','type':'STRING'}]}
    result=run_parse(source,contract,hashlib.sha256(raw).hexdigest(),len(raw),tmp_path/'scratch')
    assert result['valid'],result
    assert result['result']['preview']==[{'id':'001'}]
    bad=xlsx(row(1,cell('A1','id'))+row(2,'<c r="A2"><f>1+1</f><v>2</v></c>')).getvalue()
    source.write_bytes(bad)
    result=run_parse(source,contract,hashlib.sha256(bad).hexdigest(),len(bad),tmp_path/'scratch')
    assert result['code']=='XLSX_UNSAFE_CONTENT'


def test_kernel_blocks_files_network_processes_and_limits_memory(tmp_path):
    original=tmp_path/'original'; original.write_text('readable')
    secret=tmp_path/'secret'; secret.write_text('not-readable')
    scratch=tmp_path/'scratch'; scratch.mkdir()
    code='''
import ctypes, json, os, resource, socket, sys
from pathlib import Path
from app.parser_limits import restrict
original,scratch,secret=map(Path,sys.argv[1:])
proof=restrict(original,scratch)
assert original.read_text()=='readable'
(scratch/'ok').write_text('allowed')
for operation in (lambda:secret.read_text(),lambda:original.write_text('bad'),lambda:socket.socket(),lambda:os.fork()):
    try: operation()
    except PermissionError: pass
    else: raise AssertionError('restriction did not apply')
libc=ctypes.CDLL(None,use_errno=True); libc.syscall.restype=ctypes.c_long
for nr in (41,425,310):
    assert libc.syscall(nr,0,0,0,0,0,0)==-1 and ctypes.get_errno()==1
try: bytearray(2*1024**3)
except MemoryError: pass
else: raise AssertionError('memory bound missing')
proof['address_space_limit']=resource.getrlimit(resource.RLIMIT_AS)[0]
print(json.dumps(proof))
'''
    result=subprocess.run([sys.executable,'-c',code,str(original),str(scratch),str(secret)],
        env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1])},capture_output=True,text=True,timeout=10,check=False)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)['address_space_limit']==1792*1024**2


def test_preview_byte_budget_preserves_validation_and_prefix():
    raw=('id\n'+'x'*200000+'\nsmall\n').encode()
    result=inspect_csv(io.BytesIO(raw),[SourceField('id','STRING')])
    assert result['row_count']==2 and result['preview']==[] and result['preview_truncated']


def test_timeout_kills_and_reaps_before_cleaning_scratch(tmp_path):
    original=tmp_path/'original'; original.write_bytes(b'id\na\n')
    contract={'name':'test','data_nature':'synthetic','format':'CSV','fields':[{'name':'id','type':'STRING'}]}
    result=run_parse(original,contract,hashlib.sha256(original.read_bytes()).hexdigest(),5,tmp_path/'scratch',timeout=0)
    assert result['code']=='PARSER_TIMEOUT'
    assert list((tmp_path/'scratch').iterdir())==[]


def test_lost_heartbeat_kills_child_and_cleans_scratch(tmp_path,monkeypatch):
    from app import parse_runner
    monkeypatch.setattr(parse_runner,'HEARTBEAT_SECONDS',0.001)
    original=tmp_path/'original'; original.write_bytes(b'id\na\n')
    contract={'name':'test','data_nature':'synthetic','format':'CSV','fields':[{'name':'id','type':'STRING'}]}
    result=run_parse(original,contract,hashlib.sha256(original.read_bytes()).hexdigest(),5,tmp_path/'scratch',heartbeat=lambda:False)
    assert result['code']=='PARSER_LEASE_LOST'
    assert list((tmp_path/'scratch').iterdir())==[]
