import pytest
from app.contracts import DomainError
from app.source_csv import *
from io import BytesIO
from app.source_types import SourceField
bad1,bad2=True,1.5
def run(n):return inspect_csv(BytesIO(b"x\n1\n"),[SourceField("x","STRING")],n)
def test_a():
    with pytest.raises(ValueError):run(bad1)
    assert run(0) and run(100)
def test_b():
    with pytest.raises(ValueError):run(bad2)
    assert run(0) and run(100)
