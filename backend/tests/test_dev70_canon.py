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

    # Additional boundary assertions
    for bad,code in [({1:None},'JSON_KEY_INVALID'),((1,2),'JSON_TYPE_INVALID'),({'a':[{'b':[{True:0}]}]},'JSON_KEY_INVALID'),([{'a':[[{'b':()}]]}],'JSON_TYPE_INVALID')]:
     with pytest.raises(DomainError) as err:canonical(bad)
     assert (err.value.status,err.value.code)==(422,code)
    assert canonical({'z':[{'b':'中文','a':True}],'a':None})=='{"a":null,"z":[{"a":true,"b":"中文"}]}'.encode()
    with pytest.raises(DomainError) as err:canonical({'a':[1.5]})
    assert err.value.code=='DECIMAL_STRING_REQUIRED' 
