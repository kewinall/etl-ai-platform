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
    from test_source_xlsx import xlsx,row,cell
    from app.source_xlsx import inspect_xlsx
    from app.source_types import SourceField
    def load(n):
     attrs=' '.join('f%d="x"'%i for i in range(n))
     c=cell('A1','a').replace('<c ','<c xmlns:i="urn:i" xmlns:j="urn:j" i:same="a" j:same="b" '+attrs+' ',1)
     return inspect_xlsx(xlsx(row(1,c)),[SourceField('a','STRING')])
    assert load(124)['row_count']==0
    with pytest.raises(DomainError) as e:load(125)
    assert (e.value.status,e.value.code)==(422,'XLSX_XML_LIMIT')
    from unittest.mock import patch
    from io import BytesIO
    with patch.object(xml,'MAX_TEXT',10):
     for n in [0,1]:
      raw=BytesIO(('<r xmlns:a="u" xmlns:b="v" a:x="1" b:x="2'+'3'*n+'"/>').encode())
      if not n:assert len(list(fragments(raw,'r',['r'])))==1
      else:
       with pytest.raises(DomainError) as e:list(fragments(raw,'r',['r']))
       assert (e.value.status,e.value.code)==(422,'XLSX_XML_LIMIT')
