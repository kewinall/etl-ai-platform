"""Synthetic parser contract checks."""
from io import BytesIO
from unittest.mock import patch

import pytest
from test_source_xlsx import xlsx, row, cell

from app.contracts import DomainError
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from app.source_types import SourceField
from app.source_preview import Preview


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
    original = Preview.append
    visits = []

    def observe(self, record):
        visits.append(self.full)
        return original(self, record)

    with patch("app.source_preview.MAX_PREVIEW_BYTES", 1), patch.object(Preview, "append", observe):
        result = load(kind, fields("x"), [["a"], ["b"], ["c"]])
        assert visits == [False]
        assert result["preview_truncated"] and not result["preview"] and result["row_count"] == 3
        with pytest.raises(DomainError) as exc:
            load(kind, [SourceField("x", "INT64")], [["1"], ["2"], ["bad"]])
        assert exc.value.code == "INTEGER_INVALID"
    assert len(load(kind, fields("x"), [["a"], ["b"]], 1)["preview"]) == 1


def test_csv():
    check("csv")


def test_xlsx():
    check("xlsx")
