import pytest
from app.contracts import DomainError
from app.source_csv import *
from io import BytesIO
from app.source_types import SourceField
def bad(s,code,pos,row):
 with pytest.raises(DomainError) as e: inspect_csv(BytesIO(s),[SourceField(x,'STRING') for x in 'ab'])
 assert e.value.code==code and e.value.details==dict(field=pos,row=row)
def test_a():
    bad(b'a,c\n','CSV_HEADER_MISMATCH',2,1)
    bad(b'a,b,c\n','CSV_HEADER_MISMATCH',3,1)
def test_b():
    bad(b'a,b\nx\n','CSV_ROW_WIDTH',2,2)
    bad(b'a,b\nx,y,z\n','CSV_ROW_WIDTH',3,2)

    # Additional boundary assertions
    bad(b'z,b\n','CSV_HEADER_MISMATCH',1,1)
    bad(b'a\n','CSV_HEADER_MISMATCH',2,1)
    bad(b'a,c,d\n','CSV_HEADER_MISMATCH',2,1)
    bad(b'a,b\n1,2\n3\n','CSV_ROW_WIDTH',2,3)
    assert inspect_csv(BytesIO(b'a,b\n1,2\n'),[SourceField(x,'STRING') for x in 'ab'])['row_count']==1
