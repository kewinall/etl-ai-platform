import pytest
from app.contracts import DomainError
from app.contracts import *
bad1,bad2=b"secret",bytearray(b"secret")
def test_a():
    with pytest.raises(DomainError) as e:canonical([{"x":bad1}])
    assert (e.value.status,e.value.code)==(422,"JSON_BINARY_INVALID") and "secret" not in e.value.message
    assert canonical(["a",True])==b'["a",true]'
def test_b():
    with pytest.raises(DomainError) as e:canonical([{"x":bad2}])
    assert (e.value.status,e.value.code)==(422,"JSON_BINARY_INVALID") and "secret" not in e.value.message
    assert canonical(["a",True])==b'["a",true]'
