import pytest
from app.contracts import DomainError
from app.source_types import *
bad1,bad2=("STRING","UTC"),("DATE","")
def test_a():
    with pytest.raises(DomainError) as e:SourceField("x",bad1[0],timezone=bad1[1])
    assert (e.value.status,e.value.code,e.value.details["field"])==(422,"TIMEZONE_NOT_APPLICABLE","x")
    assert SourceField("x","DATE") and SourceField("y","DATETIME",format="ISO8601",timezone="UTC")
def test_b():
    with pytest.raises(DomainError) as e:SourceField("x",bad2[0],timezone=bad2[1])
    assert (e.value.status,e.value.code,e.value.details["field"])==(422,"TIMEZONE_NOT_APPLICABLE","x")
    assert SourceField("x","DATE") and SourceField("y","DATETIME",format="ISO8601",timezone="UTC")
