import pytest
from app.contracts import DomainError
from app.source_xml import *

def test_a():
    x=''
    with pytest.raises(DomainError) as e:qname(("urn:x",x))
    assert (e.value.status,e.value.code)==(422,"XLSX_XML_INVALID")
    assert qname(("urn:x","a"))=="{urn:x}a" and qname((None,"字"))=="字"
def test_b():
    x='  '
    with pytest.raises(DomainError) as e:qname(("urn:x",x))
    assert (e.value.status,e.value.code)==(422,"XLSX_XML_INVALID")
    assert qname(("urn:x","a"))=="{urn:x}a" and qname((None,"字"))=="字"
