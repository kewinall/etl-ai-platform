import pytest
from app.contracts import DomainError
from app.source_inference import *

def test_a():
    x=['']
    with pytest.raises(ValueError):Inference(x)
    assert Inference(["a","B"]).names==["a","B"]
def test_b():
    x=['  ']
    with pytest.raises(ValueError):Inference(x)
    assert Inference(["a","B"]).names==["a","B"]
