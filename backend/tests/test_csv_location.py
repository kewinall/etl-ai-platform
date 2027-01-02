"""Synthetic import diagnostics without raw input in the error payload."""
from hashlib import sha256
from io import BytesIO

import pytest

from app.contracts import DomainError
from app.source_csv import inspect_csv
from app.source_types import SourceField


def check(text, code, column, row):
    fields = [SourceField(key, "STRING") for key in ("id", "label", "qty")]
    with pytest.raises(DomainError) as caught:
        inspect_csv(BytesIO(text.encode()), fields, preview_limit=0)
    error = caught.value
    assert (error.status, error.code) == (422, code)
    assert error.details == {"field": column, "row": row}
    assert type(error.details["field"]) is int
    assert all(key not in error.message for key in ("secret", "label", "qty"))


@pytest.mark.parametrize("header,column", [
    ("", 1), ("secret,label,qty", 1), ("id,qty,label", 2),
    ("id,label", 3), ("id,label,qty,secret", 4),
    ('\ufeffid,"secret,extra",qty', 2), ("id,id", 2),
])
def test_header(header, column):
    check(header, "CSV_HEADER_MISMATCH", column, 1)


@pytest.mark.parametrize("record,column", [
    ("secret", 2), ("secret,x", 3), ("1,x,2,secret", 4),
    ('1,"a,b",2,secret,5', 4),
])
def test_width(record, column):
    check('id,label,qty\n1,"a\nb",2\n' + record, "CSV_ROW_WIDTH", column, 3)


def test_valid_input():
    raw = '\ufeffid,label,qty\r\n1,"北,南",2\r\n'.encode()
    fields = [SourceField(key, "STRING") for key in ("id", "label", "qty")]
    result = inspect_csv(BytesIO(raw), fields)
    assert result["digest"] == sha256(raw).hexdigest()
    assert result["bom"] and result["row_count"] == 1
    assert result["preview"] == [{"id": "1", "label": "北,南", "qty": "2"}]


def test_extra_csv():
    check("id,label,qty\n1,2,3\n4,5,6\n7", "CSV_ROW_WIDTH", 2, 4)
    check("id,label,qty,new,more", "CSV_HEADER_MISMATCH", 4, 1)
