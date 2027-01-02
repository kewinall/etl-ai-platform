import pytest
from app.contracts import DomainError
from app.source_xlsx import *
from app.source_types import SourceField
def bad(name):
 with pytest.raises(DomainError) as e: inspect_xlsx(object(),[SourceField('a','STRING')],sheet_name=name)
 assert e.value.code=='XLSX_SHEET_INVALID' and e.value.status==422
def test_a():
    for x in ['', '　', 'a'*32]: bad(x)
def test_b():
    for x in r'[]:*?/\x'[:-1]: bad('s'+x)

    # Additional boundary assertions
    from test_source_xlsx import xlsx,row,cell
    for n in [None,'a'*31,'內 部']:
     book=xlsx(row(1,cell('A1','a')),sheets=(n or 'Data',))
     assert inspect_xlsx(book,[SourceField('a','STRING')],sheet_name=n)['row_count']==0
    for n in [' ','a'*32,'測試?']:bad(n)
