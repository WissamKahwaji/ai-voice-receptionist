"""Phase 6 rules in the database: closing messages, calls per hour, bookings per day."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.db.helpers import CLINIC, book, call, first_slots

pytestmark = pytest.mark.db


def _message(conn: psycopg.Connection[Any], kind: str = "message") -> str:
    res = call(
        conn,
        "take_message",
        p_clinic=CLINIC,
        p_kind=kind,
        p_reason="wants a person",
        p_summary="Asked about braces for her son.",
        p_callback_number="054 245 1874",
    )
    return str(res["ticket"])


def test_staff_close_a_message_by_its_ticket(conn: psycopg.Connection[Any]) -> None:
    ticket = _message(conn)
    urgent = _message(conn, "emergency")
    rows = conn.execute("select ticket, kind from public.open_handoffs").fetchall()
    assert rows[0] == (urgent, "emergency")  # emergencies first
    assert (ticket, "message") in rows

    assert call(conn, "close_handoff", p_ticket=ticket.lower()) == {
        "result": "CLOSED",
        "ticket": ticket,
    }
    assert (ticket, "message") not in conn.execute(
        "select ticket, kind from public.open_handoffs"
    ).fetchall()
    assert call(conn, "close_handoff", p_ticket=ticket)["error"] == "NO_OPEN_MESSAGE"


def test_a_sixth_call_in_an_hour_from_one_caller_is_over_the_limit(
    conn: psycopg.Connection[Any],
) -> None:
    def start(caller: str | None) -> Any:
        return call(conn, "start_call", p_clinic=CLINIC, p_channel="pstn", p_caller_number=caller)

    results = [start("h:spam")["over_limit"] for _ in range(6)]
    assert results == [False] * 5 + [True]
    assert start("h:someone-else")["over_limit"] is False
    assert start(None)["over_limit"] is False  # browser calls have no caller ID


def test_a_third_booking_in_a_day_for_one_number_is_refused(
    conn: psycopg.Connection[Any],
) -> None:
    slots = [s["slot_id"] for s in first_slots(conn)]
    first = book(conn, slots[0], phone="055 000 1111", key="k1")
    assert first["result"] == "BOOKED"
    assert book(conn, slots[1], phone="055 000 1111")["result"] == "BOOKED"
    third = book(conn, slots[2], phone="+971 55 000 1111")
    assert third["error"] == "BOOKING_LIMIT"
    # A retry of the first booking is not a new booking: it still answers.
    replay = book(conn, slots[0], phone="055 000 1111", key="k1")
    assert replay["result"] == "BOOKED" and replay["replayed"] is True
    assert book(conn, slots[2], phone="055 000 2222")["result"] == "BOOKED"
