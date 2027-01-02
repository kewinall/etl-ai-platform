import pytest
from app.contracts import DomainError
from app.testset_contract import *
def case(i,patch):
    return Case(**(dict(id=i,purpose="ok",requirement_ids=["a"],samples={"s":[]},expected={"kind":"ROWS","rows":[{"a":"1"}]})|patch))
def test_a():
    x={'expected': {'kind': 'ROWS', 'rows': [{'': True}]}}
    with pytest.raises(ValueError):TestPlan(cases=[case("first",{}),case("second",x)])
    assert TestPlan(cases=[case("a",{}),case("b",{"expected":{"kind":"ERROR","code":"DATE_INVALID"}})])
def test_b():
    x={'expected': {'kind': 'ROWS', 'rows': [{' ': None}]}}
    with pytest.raises(ValueError):TestPlan(cases=[case("first",{}),case("second",x)])
    assert TestPlan(cases=[case("a",{}),case("b",{"expected":{"kind":"ERROR","code":"DATE_INVALID"}})])
