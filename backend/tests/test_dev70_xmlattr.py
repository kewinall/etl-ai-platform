import pytest
from app.contracts import DomainError
from app.source_xml import *
def send(h,n):h.startElementNS((None,"r"),None,{(None,str(i)):"a" for i in range(n)})
def test_a():
    x=257
    h=Fragments("r",[],[])
    with pytest.raises(DomainError) as e:send(h,x)
    assert (e.value.status,e.value.code,h.depth,h.seen_root)==(422,"XLSX_XML_LIMIT",0,False)
    send(h,256)
    assert h.depth==1
def test_b():
    x=512
    h=Fragments("r",[],[])
    with pytest.raises(DomainError) as e:send(h,x)
    assert (e.value.status,e.value.code,h.depth,h.seen_root)==(422,"XLSX_XML_LIMIT",0,False)
    send(h,256)
    assert h.depth==1
