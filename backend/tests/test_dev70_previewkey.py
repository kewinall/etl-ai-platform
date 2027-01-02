import pytest
from app.contracts import DomainError
from app.source_preview import *
bad1,bad2=3,"  "
def test_a():
    p=Preview()
    with pytest.raises(ValueError):p.append({bad1:"x"})
    assert not p and p.bytes==0 and not p.full
    p.append({"a":None});assert len(p)==1
def test_b():
    p=Preview()
    with pytest.raises(ValueError):p.append({bad2:"x"})
    assert not p and p.bytes==0 and not p.full
    p.append({"a":None});assert len(p)==1
