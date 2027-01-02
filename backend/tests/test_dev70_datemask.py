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
