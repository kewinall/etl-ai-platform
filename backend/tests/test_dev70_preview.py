import pytest
from app.contracts import DomainError
from app.source_preview import *

def test_a():
    p=Preview()
    p.full=True
    p.append(object())
    assert p.bytes==0 and p==[]
def test_b():
    p=Preview()
    d={'a':'hello'}
    p.append(d)
    d['a']='changed'
    assert p==[{'a':'hello'}] and p.bytes>0

    # Additional boundary assertions
    from unittest.mock import patch
    with patch('app.source_preview.MAX_PREVIEW_BYTES',30):
     p=Preview()
     d={'x':'a'}
     p.append(d)
     assert p.bytes==30 and not p.full
     p.append(d)
     assert p.full and len(p)==1
     p.append(object())
     d.clear()
     assert p==[{'x':'a'}] and p.bytes==30
