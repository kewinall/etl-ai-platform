"""Synthetic parser contract checks."""
from io import BytesIO

import pytest
from test_source_xlsx import xlsx, row, cell

from app.contracts import DomainError
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from app.source_types import SourceField


def load(kind, fields, values=(), limit=20, raw=None):
    names = [f.name for f in fields]
    if kind == "csv":
        data = "\n".join(",".join(r) for r in [names, *values]).encode()
        return inspect_csv(raw if raw is not None else BytesIO(data), fields, preview_limit=limit)
    sheet = "".join(row(n, *(cell(chr(65+i)+str(n), v) for i, v in enumerate(r)))
                    for n, r in enumerate([names, *values], 1))
    return inspect_xlsx(raw if raw is not None else xlsx(sheet), fields, preview_limit=limit)


def fields(*names):
    return [SourceField(name, "STRING") for name in names]


def check(kind):
    fs = [SourceField("a", "STRING", classification="CONFIDENTIAL"),
          SourceField("b", "BOOLEAN", classification="RESTRICTED"),
          SourceField("c", "BOOLEAN", classification="PUBLIC"), SourceField("d", "STRING")]
    data = [["private", "false", "true", "abc"], ["\\N", "\\N", "false", "xyz"]]
    result = load(kind, fs, data)
    assert result["preview"] == [
        {"a": "[REDACTED]", "b": "[REDACTED]", "c": True, "d": "abc"},
        {"a": None, "b": None, "c": False, "d": "xyz"}]
    assert result["type_suggestions"]["fields"][1]["type"] == "BOOLEAN"
    with pytest.raises(DomainError) as exc:
        load(kind, fs, [["private", "bad", "true", "x"]])
    assert exc.value.code == "BOOLEAN_INVALID"


def test_csv():
    check("csv")


def test_xlsx():
    check("xlsx")
