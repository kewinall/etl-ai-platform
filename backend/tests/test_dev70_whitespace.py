import pytest
from app.contracts import DomainError
from app.source_types import *
from app.source_types import SourceField
def test_a():
    with pytest.raises(DomainError) as e:SourceField('   ','STRING')
    assert (e.value.status,e.value.code,e.value.details)==(422,'FIELD_NAME_INVALID',{'field':'name','row':None})
    assert SourceField(' a ','STRING').name==' a '
def test_b():
    with pytest.raises(DomainError) as e:SourceField('\t\n\u3000','STRING')
    assert (e.value.status,e.value.code)==(422,'FIELD_NAME_INVALID')
    assert SourceField('資料 欄','STRING').nullable is True
