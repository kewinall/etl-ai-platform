import pytest
from app.contracts import DomainError
from app.source_inference import *

def test_a():
    x=None
    with pytest.raises(ValueError) as e:possible(x)
    assert "secret" not in str(e.value)
    assert possible("true")==({"BOOLEAN"},0,0)
    assert possible("1"*129)==(set(),0,0)
def test_b():
    x=42
    with pytest.raises(ValueError) as e:possible(x)
    assert "secret" not in str(e.value)
    assert possible("true")==({"BOOLEAN"},0,0)
    assert possible("1"*129)==(set(),0,0)
