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
    assert qname(iter(("urn:x","a")))=="{urn:x}a"
    assert qname(iter((None,"文")))=="文"
    for bad in ["　","",1,None]:
        with pytest.raises(DomainError) as err:qname(iter(("urn:x",bad)))
        assert (err.value.code,err.value.status)==("XLSX_XML_INVALID",422)
