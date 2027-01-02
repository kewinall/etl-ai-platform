import pytest
from app.contracts import DomainError
from app.source_inference import *
bad1,bad2=[],["secret","2"]
def test_a():
    m=Inference(["x"])
    with pytest.raises(ValueError) as e:m.observe(bad1)
    assert m.rows==0 and "secret" not in str(e.value)
    m.observe(["1"]);assert m.rows==1
def test_b():
    m=Inference(["x"])
    with pytest.raises(ValueError) as e:m.observe(bad2)
    assert m.rows==0 and "secret" not in str(e.value)
    m.observe(["1"]);assert m.rows==1
