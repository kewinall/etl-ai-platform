import pytest
from app.contracts import DomainError
from app.source_types import *
def bad(**kw):
 with pytest.raises(DomainError) as e:SourceField('x','INT64',**kw)
 assert e.value.code=='FIELD_OPTIONS_INVALID' and e.value.details['field']=='x' 
def test_a():
    bad(length=4)
    bad(byte_length=4)
    assert SourceField('x','STRING',length=4)
def test_b():
    bad(precision=1)
    bad(scale=0)
    assert SourceField('x','DECIMAL',precision=3,scale=1)

    # Additional boundary assertions
    for k,v in [('length',2),('byte_length',3),('scale',0),('precision',5)]:
     for typ in ['DATE','BOOLEAN']:
      with pytest.raises(DomainError) as e:SourceField('x',typ,**{k:v})
      assert e.value.code=='FIELD_OPTIONS_INVALID'
    assert SourceField('x','STRING',length=1,byte_length=4)
