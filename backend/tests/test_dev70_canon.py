import pytest
from app.contracts import DomainError
from app.contracts import *

def test_a():
    with pytest.raises(DomainError) as e: canonical([{5:'x'}])
    assert e.value.status==422 and e.value.code=='JSON_KEY_INVALID'
    assert canonical({'5':'x'})==b'{"5":"x"}'
def test_b():
    with pytest.raises(DomainError) as e: canonical({'x':[(1,2)]})
    assert e.value.status==422 and e.value.code=='JSON_TYPE_INVALID'
    assert canonical([None,True])==b'[null,true]'
