"""Offset and representable-range boundaries for source timestamps."""
import pytest

from app.contracts import DomainError
from app.source_types import SourceField, parse_cell


def field(zone):
    return SourceField("stamp", "DATETIME", format="ISO8601", timezone=zone)


def invalid(value, zone):
    with pytest.raises(DomainError) as caught:
        parse_cell(value, field(zone), 7)
    error = caught.value
    assert (error.status, error.code) == (422, "DATETIME_INVALID")
    assert error.details == {"field": "stamp", "row": 7}
    assert value not in error.message


@pytest.mark.parametrize("offset,zone", [
    ("+00:60", "Etc/GMT-1"), ("-00:60", "Etc/GMT+1"),
    ("+01:60", "Etc/GMT-2"), ("-01:60", "Etc/GMT+2"),
    ("+04:90", "Asia/Kolkata"), ("+24:00", "UTC"), ("-24:00", "UTC"),
    ("+00:99", "UTC"), ("-00:99", "UTC"),
])
def test_offset(offset, zone):
    invalid("2026-01-01T08:12:13.125" + offset, zone)


@pytest.mark.parametrize("value", [
    "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00",
])
def test_range(value):
    invalid(value, "UTC")


def test_valid_and_dst():
    for value, zone, expected in [
        ("2026-01-01T01:02:03Z", "UTC", "2026-01-01T01:02:03+00:00"),
        ("2026-01-01T01:02:03", "UTC", "2026-01-01T01:02:03+00:00"),
        ("2026-01-01T01:02:03.5+05:45", "Asia/Kathmandu", "2026-01-01T01:02:03.500000+05:45"),
        ("2026-01-01T01:02:03-03:30", "America/St_Johns", "2026-01-01T01:02:03-03:30"),
    ]:
        assert parse_cell(value, field(zone)) == expected
    for local in ("2026-03-08T02:30:00", "2026-11-01T01:30:00"):
        invalid(local, "America/New_York")
    invalid("2026-01-01T00:00:00+01:00", "UTC")


def test_extra_datetime():
    invalid("2026-01-01T00:00:00+05:75", "Asia/Yangon")
    invalid("0001-01-01T00:00:00+23:59", "UTC")
