import pytest
from app.contracts import DomainError
from app.source_inference import *
bad1,bad2=["x","x"],[str(i) for i in range(1024)]+["0"]
def test_a():
    with pytest.raises(ValueError):Inference(bad1)
    assert Inference(["A","a"]).names==["A","a"]
def test_b():
    with pytest.raises(ValueError):Inference(bad2)
    assert Inference(["A","a"]).names==["A","a"]
