import pytest
from app.contracts import DomainError
from app.source_xlsx import *
from app.source_types import SourceField
class Probe:
    def seek(self,*a):raise EOFError
def call(**kw):inspect_xlsx(Probe(),[SourceField("a","STRING")],**kw)
def test_a():
    x={'preview_limit': True}
    with pytest.raises(DomainError) as e:call(**x)
    assert (e.value.status,e.value.code)==(422,'XLSX_RANGE_INVALID')
    for n in (0,100):
        with pytest.raises(EOFError):call(sheet_name="工作表",preview_limit=n)
def test_b():
    x={'preview_limit': 1.5}
    with pytest.raises(DomainError) as e:call(**x)
    assert (e.value.status,e.value.code)==(422,'XLSX_RANGE_INVALID')
    for n in (0,100):
        with pytest.raises(EOFError):call(sheet_name="工作表",preview_limit=n)
