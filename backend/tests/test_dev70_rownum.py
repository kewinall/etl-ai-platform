import pytest
from app.contracts import DomainError
from app.source_xlsx import *
bad1,bad2=("A1048577",1048577),("B1",True)
def test_a():
    with pytest.raises(DomainError) as e:column_index(*bad1)
    assert (e.value.status,e.value.code,e.value.details['row'])==(422,'XLSX_CELL_REFERENCE',bad1[1])
    assert column_index("Z1048576",1048576)==26
def test_b():
    with pytest.raises(DomainError) as e:column_index(*bad2)
    assert (e.value.status,e.value.code,e.value.details['row'])==(422,'XLSX_CELL_REFERENCE',bad2[1])
    assert column_index("Z1048576",1048576)==26
