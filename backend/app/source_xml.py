"""Bounded SAX fragments: never build a whole worksheet/shared-string tree."""
from collections import deque
from xml.etree.ElementTree import Element, SubElement
from xml.sax import SAXException
from xml.sax.handler import ContentHandler

from defusedxml.common import DefusedXmlException
from defusedxml.expatreader import DefusedExpatParser

from app.contracts import DomainError

MAX_DEPTH=64
MAX_TEXT=1024*1024
MAX_FRAGMENT_NODES=100_000


def qname(name):
    uri,local=name
    return '{'+uri+'}'+local if uri else local


def invalid(code='XLSX_XML_INVALID',message='Excel XML 結構無效。'):
    raise DomainError(422,code,message)


class Fragments(ContentHandler):
    def __init__(self, root, selected, forbidden):
        super().__init__()
        self.root,self.selected,self.forbidden=root,set(selected),set(forbidden)
        self.depth=0
        self.seen_root=False
        self.stack=[]
        self.texts=[]
        self.sizes=[]
        self.capture_depth=None
        self.completed=deque()
        self.nodes=0
        self.text_size=0

    def startElementNS(self,name,q,attrs):
        tag=qname(name)
        self.depth+=1
        if self.depth>MAX_DEPTH:
            invalid('XLSX_XML_LIMIT','Excel XML 巢狀深度超過限制。')
        if not self.seen_root:
            self.seen_root=True
            if tag!=self.root:
                invalid('XLSX_XML_ROOT','Excel XML namespace 或根元素不支援。')
        if tag in self.forbidden:
            invalid('XLSX_UNSAFE_CONTENT','Excel 不允許公式、合併儲存格或外部內容。')
        attributes={qname(k):v for k,v in attrs.items()}
        if len(attributes) > 128 or sum(len(k) + len(v) for k, v in attributes.items()) > MAX_TEXT: invalid('XLSX_XML_LIMIT','Excel XML 屬性超過限制。')
        if any(len(k)+len(v)>MAX_TEXT for k,v in attributes.items()):
            invalid('XLSX_XML_LIMIT','Excel XML 屬性超過限制。')
        if self.capture_depth is None and tag in self.selected:
            self.capture_depth=self.depth
            self.nodes=0
            self.text_size=0
            self.stack=[Element(tag,attributes)]
            self.texts=[[]]
            self.sizes=[0]
        elif self.capture_depth is not None:
            self.stack.append(SubElement(self.stack[-1],tag,attributes))
            self.texts.append([])
            self.sizes.append(0)
        if self.capture_depth is not None:
            self.nodes+=1
            if self.nodes>MAX_FRAGMENT_NODES:
                invalid('XLSX_XML_LIMIT','單筆 Excel 結構超過節點限制。')

    def characters(self,content):
        if self.capture_depth is not None:
            self.text_size+=len(content)
            # The fragment can contain many cells, but each node remains bounded.
            self.sizes[-1]+=len(content)
            if self.sizes[-1]>MAX_TEXT:
                invalid('XLSX_CELL_LIMIT','Excel 單一文字節點超過限制。')
            self.texts[-1].append(content)

    def endElementNS(self,name,q):
        if self.capture_depth is not None:
            self.stack[-1].text=''.join(self.texts.pop())
            self.sizes.pop()
        if self.capture_depth==self.depth:
            self.completed.append(self.stack[0])
            self.stack=[]
            self.capture_depth=None
        elif self.capture_depth is not None:
            self.stack.pop()
        self.depth-=1


def fragments(stream,root,selected,forbidden=()):
    handler=Fragments(root,selected,forbidden)
    parser=DefusedExpatParser(namespaceHandling=True,forbid_dtd=True,
                             forbid_entities=True,forbid_external=True)
    parser.setContentHandler(handler)
    try:
        while chunk:=stream.read(65536):
            parser.feed(chunk)
            while handler.completed:
                yield handler.completed.popleft()
        parser.close()
        while handler.completed:
            yield handler.completed.popleft()
        if not handler.seen_root or handler.depth:
            invalid()
    except (SAXException,DefusedXmlException):
        invalid('XLSX_XML_INVALID','Excel XML 無效或包含禁止的 DTD/entity。')
