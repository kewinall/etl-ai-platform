import pytest
from app.contracts import DomainError
from app.testset_contract import *
def plan(p,ids):
 return TestPlan(cases=[Case(id='c',purpose=p,requirement_ids=ids,samples={},expected=ExpectedRows(kind='ROWS',rows=[]))])
def test_a():
    with pytest.raises(ValueError): plan('　 ',['a'])
    assert plan('ok',['a'])
def test_b():
    with pytest.raises(ValueError): plan('ok',['a','b','a'])
    assert plan('ok',['a','b'])

    # Additional boundary assertions
    for n in [' ', '\n', '　']:
     with pytest.raises(ValueError):plan(n,['a'])
    for ids in [['a','a'],['a','b','b']]:
     with pytest.raises(ValueError):plan('ok',ids)
    assert plan(' x ',['a','A']).cases[0].purpose==' x '
