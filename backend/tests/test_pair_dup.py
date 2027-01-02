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
    for names, expected in [(("private", "private"), 2), (("a", "b", "b", "a"), 3),
                            (("a", "b", "c", "a"), 4), (("東", "西", "東"), 3)]:
        with pytest.raises(DomainError) as exc:
            load(kind, fields(*names), raw=object())
        assert (exc.value.status, exc.value.code) == (422, "SOURCE_CONTRACT_INVALID")
        assert exc.value.details == {"field": expected, "row": None}
        assert "private" not in exc.value.message
    assert load(kind, fields("a", "A"))["row_count"] == 0


def test_csv():
    check("csv")


def test_xlsx():
    check("xlsx")
