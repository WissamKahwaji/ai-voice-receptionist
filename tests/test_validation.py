"""Unit tests for the data validation rules, plus one test on the real dataset."""

from __future__ import annotations

import pytest

from ingest.seed import DEFAULT_DATA_DIR, validate_all
from ingest.validation import (
    FRIDAY,
    Severity,
    Span,
    parse_hours,
    validate_clinic_row,
    validate_services,
)

# ----------------------------------------------------------------- parse_hours


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("09:00-21:00", [Span(540, 1260)]),
        ("09:00-12:00, 16:00-21:00", [Span(540, 720), Span(960, 1260)]),
        ("00:00-24:00", [Span(0, 1440)]),
        ("Closed", []),
    ],
)
def test_parse_hours_valid(text: str, expected: list[Span]) -> None:
    assert parse_hours(text) == expected


@pytest.mark.parametrize(
    "text", ["", "9-5", "21:00-09:00", "09:00-25:00", "09:00-13:00, 12:00-18:00"]
)
def test_parse_hours_invalid(text: str) -> None:
    with pytest.raises(ValueError):
        parse_hours(text)


def test_24_00_formats_for_postgres() -> None:
    assert Span(0, 1440).close_time == "24:00"


# ----------------------------------------------------------------- clinic rows


def _row(**overrides: str) -> dict[str, str]:
    row = {
        "clinic_id": "DXB-DC-0999",
        "clinic_name": "Test Dental",
        "area": "JLT",
        "latitude": "25.07",
        "longitude": "55.14",
        "clinic_type": "General Dentistry",
        "price_level": "2",
        "dental_chairs": "3",
        "rating": "4.5",
        "review_count": "120",
        "emergency_service": "False",
        "online_booking": "True",
        "weekday_hours": "09:00-21:00",
        "friday_hours": "Closed",
        "languages_spoken": "English|Arabic",
        "insurance_accepted": "Daman|None (self-pay)",
        "monthly_revenue_aed": "300000",
        "monthly_operating_cost_aed": "250000",
        "missed_call_rate_pct": "15.0",
        "no_show_rate_pct": "9.0",
    }
    row.update(overrides)
    return row


def test_good_row_loads_cleanly() -> None:
    record, issues = validate_clinic_row(_row())
    assert record is not None
    assert issues == []
    assert FRIDAY not in record.hours  # closed = no row
    assert record.operational["languages"] == ["en", "ar"]
    assert record.insurers == ["Daman"]  # self-pay is not an insurer


@pytest.mark.parametrize(
    "overrides",
    [
        {"clinic_id": "CLINIC-1"},
        {"price_level": "7"},
        {"dental_chairs": "0"},
        {"latitude": "55.14", "longitude": "25.07"},  # swapped
        {"weekday_hours": "nine to five"},
    ],
)
def test_bad_operational_data_is_rejected(overrides: dict[str, str]) -> None:
    record, issues = validate_clinic_row(_row(**overrides))
    assert record is None
    assert issues[0].severity is Severity.REJECT


def test_unknown_friday_hours_are_not_closed() -> None:
    record, issues = validate_clinic_row(_row(friday_hours=""))
    assert record is not None
    assert FRIDAY in record.hours_unknown
    assert FRIDAY not in record.hours
    assert issues[0].severity is Severity.FLAG


def test_impossible_percentage_is_flagged_and_nulled() -> None:
    record, issues = validate_clinic_row(_row(missed_call_rate_pct="182"))
    assert record is not None
    assert record.metrics["missed_call_rate_pct"] is None
    assert [i.field for i in issues] == ["missed_call_rate_pct"]


def test_service_without_duration_is_rejected() -> None:
    ok, issues = validate_services(
        [{"service_id": "SV-X", "name": "Add-on", "duration_min": 0, "provider_ids": []}],
        known_providers=set(),
    )
    assert ok == []
    assert issues[0].field == "duration_min"


# ----------------------------------------------------------------- real dataset


def test_real_dataset_validates_as_expected() -> None:
    """Pins today's known issues. If the data changes, this tells you what moved."""
    result, kb = validate_all(DEFAULT_DATA_DIR)
    assert len(result.clinics) == 300
    flagged = {(i.record, i.field) for i in result.flagged}
    assert ("DXB-DC-0119", "missed_call_rate_pct") in flagged  # planted error: 182%
    assert ("DXB-DC-0255", "monthly_revenue_aed") in flagged  # planted error: annual in monthly
    assert ("DXB-DC-0211", "monthly_operating_cost_aed") in flagged  # only visible as a ratio
    assert [i.record for i in result.rejected] == ["SV-032"]  # IV sedation: no duration
    assert len(kb["valid_services"]) == 24
