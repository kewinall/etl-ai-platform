import pytest
from app.contracts import DomainError
from app.contracts import *
bad1,bad2=b"secret",bytearray(b"secret")
def test_a():
    with pytest.raises(DomainError) as e:canonical([{"x":bad1}])
    assert (e.value.status,e.value.code)==(422,"JSON_BINARY_INVALID") and "secret" not in e.value.message
    import sys
    for value in (b"secret",bytearray(b"secret")):
        for _ in range(sys.getrecursionlimit()//3+40):value={"x":[(value,)]}
        with pytest.raises(DomainError) as err:canonical(value)
        assert (err.value.status,err.value.code)==(422,"JSON_BINARY_INVALID")
        assert "secret" not in str(vars(err.value))
    for obj in [b"secret",b"",bytearray(),bytearray(b"secret"),1.0]:
        with pytest.raises(DomainError) as err:canonical({"a":[(obj,)]})
        assert err.value.status==422 and err.value.code==("DECIMAL_STRING_REQUIRED" if type(obj) is float else "JSON_BINARY_INVALID")
        assert "secret" not in str(vars(err.value))
    assert canonical({"a":[("x",)]})==b'{"a":[["x"]]}'
    assert canonical(["a",True])==b'["a",true]'
def test_b():
    with pytest.raises(DomainError) as e:canonical([{"x":bad2}])
    assert (e.value.status,e.value.code)==(422,"JSON_BINARY_INVALID") and "secret" not in e.value.message
    import sys
    for value in (b"secret",bytearray(b"secret")):
        for _ in range(sys.getrecursionlimit()//3+40):value={"x":[(value,)]}
        with pytest.raises(DomainError) as err:canonical(value)
        assert (err.value.status,err.value.code)==(422,"JSON_BINARY_INVALID")
        assert "secret" not in str(vars(err.value))
    for obj in [b"secret",b"",bytearray(),bytearray(b"secret"),1.0]:
        with pytest.raises(DomainError) as err:canonical({"a":[(obj,)]})
        assert err.value.status==422 and err.value.code==("DECIMAL_STRING_REQUIRED" if type(obj) is float else "JSON_BINARY_INVALID")
        assert "secret" not in str(vars(err.value))
    assert canonical({"a":[("x",)]})==b'{"a":[["x"]]}'
    assert canonical(["a",True])==b'["a",true]'
