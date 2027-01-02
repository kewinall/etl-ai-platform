import pytest
from app.contracts import DomainError
from app.testset_contract import *
bad1,bad2="","　 "
def make(x):return TestPlan(cases=[Case(id="c",purpose="ok",requirement_ids=["a"],samples=x,expected=ExpectedRows(kind="ROWS",rows=[]))])
def test_a():
    with pytest.raises(ValueError):make({bad1:[]})
    assert make({}) and make({"來源":[]})
def test_b():
    with pytest.raises(ValueError):make({bad2:[]})
    assert make({}) and make({"來源":[]})
