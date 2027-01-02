import pytest
from app.contracts import DomainError
from app.source_xlsx import *

def test_a():
    x=b'A1'
    with pytest.raises(DomainError) as e:column_index(x,1)
    assert (e.value.code,e.value.status,e.value.details["row"])==("XLSX_CELL_REFERENCE",422,1)
    assert column_index("AA1",1)==27
def test_b():
    x=42
    with pytest.raises(DomainError) as e:column_index(x,1)
    assert (e.value.code,e.value.status,e.value.details["row"])==("XLSX_CELL_REFERENCE",422,1)
    assert column_index("AA1",1)==27
