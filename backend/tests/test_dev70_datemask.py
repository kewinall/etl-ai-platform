import pytest
from app.contracts import DomainError
from app.source_types import *

def test_a():
    x={'type': 'DATE', 'format': 'MDY'}
    with pytest.raises(DomainError) as e:SourceField(**({"name":"f","type":"STRING"}|x))
    assert (e.value.status,e.value.code)==(422,"DATE_FORMAT_INVALID")
    assert SourceField("中"*200,"STRING",length=1048576,byte_length=1048576)
    assert SourceField("d","DATE",format="YYYY-MM-DD") and SourceField("f","DECIMAL",precision=9,scale=0)
def test_b():
    x={'type': 'DATE', 'format': ''}
    with pytest.raises(DomainError) as e:SourceField(**({"name":"f","type":"STRING"}|x))
    assert (e.value.status,e.value.code)==(422,"DATE_FORMAT_INVALID")
    assert SourceField("中"*200,"STRING",length=1048576,byte_length=1048576)
    assert SourceField("d","DATE",format="YYYY-MM-DD") and SourceField("f","DECIMAL",precision=9,scale=0)
    class Mask(str):pass
    for valid in [None,"YYYY-MM-DD",Mask("YYYY-MM-DD")]:
        assert SourceField("x","DATE",format=valid).format==valid
    for bad in [False,[],42,"","yyyy-mm-dd"]:
        with pytest.raises(DomainError) as err:SourceField("x","DATE",format=bad)
        assert (err.value.code,err.value.status)==("DATE_FORMAT_INVALID",422)
