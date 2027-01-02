import pytest
from app.contracts import DomainError
from app.design_contract import *
ok='aaaabbbb-cccc-4ddd-8888-123456789abc'
def make(a,b):return SourceBinding(id='s',source_id=a,contract_revision_id=b)
def test_a():
    for pair in [(ok.upper(),ok),(ok,ok.upper()),(ok.replace("-","")+"----",ok),(ok,ok.replace("-","")+"----")]:
     with pytest.raises(ValueError): make(*pair)
    assert make(ok,ok)
def test_b():
    n='00000000-0000-0000-0000-000000000000'
    for pair in [(n,ok),(ok,n)]:
     with pytest.raises(ValueError): make(*pair)

    # Additional boundary assertions
    for bad in ['-'*36,ok.replace('-','')+'----','00000000-0000-0000-0000-000000000000']:
     for pair in [(ok,bad),(bad,ok)]:
      with pytest.raises(ValueError):make(*pair)
    assert make(ok,ok).contract_revision_id==ok
