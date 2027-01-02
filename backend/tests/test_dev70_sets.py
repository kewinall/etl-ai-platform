import pytest
from app.contracts import DomainError
from app.contracts import *

def test_a():
    with pytest.raises(DomainError) as e:canonical({'a':[{'secret'}]})
    assert (e.value.status,e.value.code)==(422,'JSON_SET_INVALID') and 'secret' not in e.value.message and not e.value.details
    assert canonical({'z':1,'a':True})==b'{"a":true,"z":1}'
def test_b():
    with pytest.raises(DomainError) as e:canonical([frozenset()])
    assert (e.value.status,e.value.code)==(422,'JSON_SET_INVALID')
    with pytest.raises(DomainError) as e:canonical([1.5])
    assert e.value.code=='DECIMAL_STRING_REQUIRED'
