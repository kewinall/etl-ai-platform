import pytest
from app.contracts import DomainError
from app.source_contracts import *
def make(n):
 return ContractInput(name='r',data_nature='d',format='XLSX',fields=[FieldInput(name='x',type='STRING')],sheet_name=n)
def test_a():
    with pytest.raises(ValueError): make('　 ')
    assert make(None).sheet_name is None
def test_b():
    for x in ["'abc","abc'"]:
     with pytest.raises(ValueError): make(x)
    assert make("a'b").sheet_name=="a'b" 

    # Additional boundary assertions
    for n in ["'","'a'",' ','\t']:
     with pytest.raises(ValueError):make(n)
    for n in ['a'*31,' a ','中文']:assert make(n).sheet_name==n
