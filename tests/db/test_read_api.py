"""Read-only Clinic API: facts, services, availability, and who may call what."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import psycopg
import pytest

from tests.db.helpers import CLINIC, call, dubai_today, first_slots

pytestmark = pytest.mark.db


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("050 123 4567", "+971501234567"),
        ("+971 50 123 4567", "+971501234567"),
        ("00971501234567", "+971501234567"),
        ("04 555 0142", "+97145550142"),
        ("971-4-555-0142", "+97145550142"),
        ("12345", None),
        ("+44 20 7946 0958", None),  # not a UAE number
        ("", None),
    ],
)
def test_phone_normalisation(conn: psycopg.Connection[Any], raw: str, expected: str | None) -> None:
    row = conn.execute("select internal.normalize_uae_phone(%s)", (raw,)).fetchone()
    assert row is not None
    assert row[0] == expected


def test_call_context_has_dubai_date(conn: psycopg.Connection[Any]) -> None:
    ctx = call(conn, "get_call_context", p_clinic=CLINIC)
    assert ctx["clinic_name"] == "Pearl Coast Dental Clinic"
    assert ctx["timezone"] == "Asia/Dubai"
    assert date.fromisoformat(ctx["today"])  # a real date, not "today"
    assert isinstance(ctx["open_now"], bool)


def test_unknown_clinic_fails_loudly(conn: psycopg.Connection[Any]) -> None:
    """A wrong clinic id is a deployment bug: an exception, not a polite JSON error."""
    with pytest.raises(psycopg.errors.NoDataFound):
        call(conn, "get_clinic_info", p_clinic="NOPE-0000", p_topic="hours")


def test_hours_come_from_the_hours_table(conn: psycopg.Connection[Any]) -> None:
    info = call(conn, "get_clinic_info", p_clinic=CLINIC, p_topic="hours")
    weekly = info["facts"]["weekly"]
    assert len(weekly) == 7
    friday = next(d for d in weekly if d["weekday"] == "Friday")
    assert (friday["open"], friday["close"]) == ("14:00", "21:00")  # opens after Jumu'ah
    assert "Last appointment is booked 30 minutes before closing." in info["facts"]["notes"]


def test_stored_fact_topics(conn: psycopg.Connection[Any]) -> None:
    info = call(conn, "get_clinic_info", p_clinic=CLINIC, p_topic="Location ")  # forgiving input
    assert "Al Wasl Road" in info["facts"]["address"]
    assert "parking" in info["facts"]


def test_unknown_topic_lists_the_valid_ones(conn: psycopg.Connection[Any]) -> None:
    info = call(conn, "get_clinic_info", p_clinic=CLINIC, p_topic="weather")
    assert info["error"] == "UNKNOWN_TOPIC"
    assert {"hours", "insurance", "dentists", "payment"} <= set(info["available_topics"])


def test_insurance_splits_direct_billing(conn: psycopg.Connection[Any]) -> None:
    facts = call(conn, "get_clinic_info", p_clinic=CLINIC, p_topic="insurance")["facts"]
    assert "Allianz Care" in facts["not_direct_billing"]
    assert "Allianz Care" not in facts["direct_billing"]


def test_list_services_by_category(conn: psycopg.Connection[Any]) -> None:
    res = call(conn, "list_services", p_clinic=CLINIC, p_category="preventive")
    codes = {s["code"] for s in res["services"]}
    assert "SV-010" in codes
    assert all(s["category"] == "Preventive" for s in res["services"])
    assert "Preventive" in res["categories"]
    assert "after the dentist examines" in res["price_note"]


def test_slots_are_few_valid_and_spread(conn: psycopg.Connection[Any]) -> None:
    slots = first_slots(conn, "SV-001", days=6)
    assert 1 <= len(slots) <= 5
    # SV-001 (new patient exam) is performed by DR-01 only.
    assert {s["dentist_id"] for s in slots} == {"DR-01"}
    # Spread: never two offers in the same clock hour of the same day.
    hours = [(s["date"], s["time"][:2]) for s in slots]
    assert len(hours) == len(set(hours))
    for s in slots:
        assert s["slot_id"] == f"DR-01_{s['date'].replace('-', '')}T{s['time'].replace(':', '')}"
        assert date.fromisoformat(s["date"]).strftime("%A") == s["weekday"]


def test_no_slots_when_the_provider_does_not_work(conn: psycopg.Connection[Any]) -> None:
    """DR-01 (the only SV-001 provider) never works on Thursday or Friday."""
    today = dubai_today(conn)
    thursday = today + timedelta(days=(3 - today.weekday()) % 7 or 7)
    res = call(
        conn,
        "find_available_slots",
        p_clinic=CLINIC,
        p_service_code="SV-001",
        p_date_from=thursday,
        p_date_to=thursday + timedelta(days=1),
    )
    assert res["result"] == "NO_AVAILABILITY"
    assert res["slots"] == []


def test_time_of_day_filter(conn: psycopg.Connection[Any]) -> None:
    today = dubai_today(conn)
    res = call(
        conn,
        "find_available_slots",
        p_clinic=CLINIC,
        p_service_code="SV-001",
        p_date_from=today + timedelta(days=1),
        p_date_to=today + timedelta(days=7),
        p_time_of_day="evening",
    )
    assert res["slots"], res
    assert all(s["time"] >= "17:00" for s in res["slots"])


def test_past_dates_are_clamped_to_today(conn: psycopg.Connection[Any]) -> None:
    res = call(
        conn,
        "find_available_slots",
        p_clinic=CLINIC,
        p_service_code="SV-001",
        p_date_from=date(2020, 1, 1),
    )
    assert date.fromisoformat(res["searched"]["from"]) >= dubai_today(conn) - timedelta(days=1)


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"p_service_code": "SV-999"}, "UNKNOWN_SERVICE"),
        ({"p_service_code": "SV-011"}, "NOT_BOOKABLE_BY_PHONE"),  # deep cleaning needs an exam
        ({"p_service_code": "SV-001", "p_dentist_id": "DR-99"}, "UNKNOWN_DENTIST"),
        ({"p_service_code": "SV-001", "p_time_of_day": "midnight"}, "INVALID_TIME_OF_DAY"),
    ],
)
def test_slot_search_errors_are_actionable(
    conn: psycopg.Connection[Any], kwargs: dict[str, Any], error: str
) -> None:
    res = call(
        conn, "find_available_slots", p_clinic=CLINIC, p_date_from=dubai_today(conn), **kwargs
    )
    assert res["error"] == error


def test_browser_keys_cannot_call_the_api(conn: psycopg.Connection[Any]) -> None:
    """The publishable key (role anon) ships in web pages. It must not book anything."""
    conn.execute("set local role anon")
    assert conn.execute("select public.keepalive()").fetchone() == ("ok",)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select public.get_call_context('DXB-DC-0001')")


def test_only_keepalive_is_open_to_browser_keys(conn: psycopg.Connection[Any]) -> None:
    """Every function in public and internal, including ones later migrations
    add, is closed to anon and authenticated, except keepalive. A function
    added without a revoke used to slip through (see the Phase 3 migration)."""
    rows = conn.execute(
        """
        select n.nspname || '.' || p.proname, r.rolname
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
          cross join pg_roles r
         where n.nspname in ('public', 'internal')
           and r.rolname in ('anon', 'authenticated')
           and has_function_privilege(r.oid, p.oid, 'execute')
         order by 1, 2
        """
    ).fetchall()
    assert rows == [("public.keepalive", "anon")]


def test_browser_keys_cannot_reach_helpers(conn: psycopg.Connection[Any]) -> None:
    conn.execute("set local role anon")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select internal.normalize_uae_phone('0501234567')")
