import pytest
from app.contracts import DomainError
from app.source_inference import *
def get(*rows):
 m=Inference(['x'])
 for x in rows:m.observe([x])
 return m.snapshot(include_all_null=True)['fields'][0]
def test_a():
    x=get('1'*38,'0.5')
    assert x['type']=='STRING' and 'precision' not in x and 'scale' not in x
    assert get('1'*37,'0.5')['precision']==38
def test_b():
    assert get('','')['all_null'] is True
    assert get()['all_null'] is False and get('','1')['all_null'] is False
    m=Inference(['x'])
    m.observe([''])
    old=m.snapshot()['fields'][0]
    assert 'all_null' not in old and m.snapshot(include_all_null=True)['fields'][0]==dict(old,all_null=True)

    # Additional boundary assertions
    for n in (36,37,38):
     x=get('9'*n,'0.12')
     assert x['type']==('DECIMAL' if n==36 else 'STRING')
     assert ('scale' in x)==(n==36)
    assert get(None,'')['all_null'] and not get('x','')['all_null']
