import pytest
from app.contracts import DomainError
from app.source_xml import *
import app.source_xml as xml
def start(attrs):
 Fragments('r',[],[]).startElementNS((None,'r'),None,{(None,k):v for k,v in attrs.items()})
def test_a():
    start({str(i):'' for i in range(128)})
    with pytest.raises(DomainError) as e:start({str(i):'' for i in range(129)})
    assert e.value.code=='XLSX_XML_LIMIT'
def test_b():
    from unittest.mock import patch
    with patch.object(xml,'MAX_TEXT',6):
     start({'a':'12','b':'34'})
     with pytest.raises(DomainError) as e:start({'a':'12','b':'345'})
     assert e.value.code=='XLSX_XML_LIMIT'

    # Additional boundary assertions
    from unittest.mock import patch
    with patch.object(xml,'MAX_TEXT',4):
     start({'鍵':'字','a':'b'})
     with pytest.raises(DomainError) as e:start({'鍵':'字','a':'bc'})
     assert e.value.code=='XLSX_XML_LIMIT'
    start({})
