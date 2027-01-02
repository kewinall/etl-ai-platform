import pytest
from app.contracts import DomainError
from app.source_preview import *

def test_a():
    x={'x': b'a'}
    p=Preview()
    p.append({"a":"1","b":True,"c":None})
    old=list(p),p.bytes,p.full
    with pytest.raises(ValueError):p.append(x)
    assert (list(p),p.bytes,p.full)==old and len(p)==1
def test_b():
    x={'x': bytearray(b'')}
    p=Preview()
    p.append({"a":"1","b":True,"c":None})
    old=list(p),p.bytes,p.full
    with pytest.raises(ValueError):p.append(x)
    assert (list(p),p.bytes,p.full)==old and len(p)==1
