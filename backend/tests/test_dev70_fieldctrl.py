import pytest
from app.contracts import DomainError
from app.source_types import *
bad1,bad2="a\rb","x\ty\n"
def test_a():
    with pytest.raises(DomainError) as e:SourceField(bad1,"STRING")
    assert (e.value.code,e.value.status,e.value.details["field"])==("FIELD_NAME_INVALID",422,"name")
    assert SourceField(" a b ","STRING").name==" a b "
def test_b():
    with pytest.raises(DomainError) as e:SourceField(bad2,"STRING")
    assert (e.value.code,e.value.status,e.value.details["field"])==("FIELD_NAME_INVALID",422,"name")
    assert SourceField(" a b ","STRING").name==" a b "
