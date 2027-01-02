import pytest
from app.contracts import DomainError
from app.contracts import *
bad1,bad2=b"secret",bytearray(b"secret")
def test_a():
    with pytest.raises(DomainError) as e:canonical([{"x":bad1}])
    assert (e.value.status,e.value.code)==(422,"JSON_BINARY_INVALID") and "secret" not in e.value.message
    import signal
    def exceeded(*args):raise AssertionError("cycle timeout")
    a=[];a.append(a)
    d={};d["s"]=d
    l=[];t=(l,);l.append(t)
    old=signal.signal(signal.SIGALRM,exceeded)
    try:
        for x in [a,d,t]:
            signal.alarm(1)
            with pytest.raises((ValueError,DomainError,RecursionError)):canonical(x)
            signal.alarm(0)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,old)
    child={"x":1}
    assert canonical([child,child])==b'[{"x":1},{"x":1}]'
    class Rows(dict):
        def values(self):return iter(super().values())
    assert canonical(Rows(a=1))==b'{"a":1}'
    assert canonical({1.5:0})==b'{"1.5":0}'
    for value in [b"secret",bytearray(b"secret")]:
        with pytest.raises(DomainError) as err:canonical(Rows(a=[value]))
        assert (err.value.status,err.value.code)==(422,"JSON_BINARY_INVALID")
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
    import signal
    def exceeded(*args):raise AssertionError("cycle timeout")
    a=[];a.append(a)
    d={};d["s"]=d
    l=[];t=(l,);l.append(t)
    old=signal.signal(signal.SIGALRM,exceeded)
    try:
        for x in [a,d,t]:
            signal.alarm(1)
            with pytest.raises((ValueError,DomainError,RecursionError)):canonical(x)
            signal.alarm(0)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,old)
    child={"x":1}
    assert canonical([child,child])==b'[{"x":1},{"x":1}]'
    class Rows(dict):
        def values(self):return iter(super().values())
    assert canonical(Rows(a=1))==b'{"a":1}'
    assert canonical({1.5:0})==b'{"1.5":0}'
    for value in [b"secret",bytearray(b"secret")]:
        with pytest.raises(DomainError) as err:canonical(Rows(a=[value]))
        assert (err.value.status,err.value.code)==(422,"JSON_BINARY_INVALID")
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
