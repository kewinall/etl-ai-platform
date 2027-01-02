import pytest
from app.contracts import DomainError
from app.source_xml import *
bad1,bad2="a"*256,"字"*300
def start(n):
 h=Fragments(n,[],[]);h.startElementNS((None,n),None,{})
 return h.depth
def test_a():
    h=Fragments(bad1,[],[])
    with pytest.raises(DomainError) as e:h.startElementNS((None,bad1),None,{})
    assert e.value.code=="XLSX_XML_LIMIT" and h.depth==0
    assert start("z"*255)==1
def test_b():
    h=Fragments(bad2,[],[])
    with pytest.raises(DomainError) as e:h.startElementNS((None,bad2),None,{})
    assert e.value.code=="XLSX_XML_LIMIT" and h.depth==0
    assert start("z"*255)==1
