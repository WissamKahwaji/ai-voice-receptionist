"""Helpers shared by the database tests (fixtures are in conftest.py)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import psycopg
from psycopg import sql

CLINIC = "DXB-DC-0001"


def call(conn: psycopg.Connection[Any], fn: str, **params: Any) -> Any:
    """Call public.<fn> with named arguments, exactly like the HTTP API does.

    PostgREST maps a JSON body {"p_clinic": ...} to named arguments; using
    named notation here means the tests exercise the same signatures.
    """
    query = sql.SQL("select public.{fn}({args})").format(
        fn=sql.Identifier(fn),
        args=sql.SQL(", ").join(
            sql.SQL("{} => {}").format(sql.Identifier(k), sql.Placeholder(k)) for k in params
        ),
    )
    row = conn.execute(query, params).fetchone()
    assert row is not None
    return row[0]


def book(
    conn: psycopg.Connection[Any],
    slot_id: str,
    *,
    service: str = "SV-001",
    name: str | None = None,
    phone: str = "050 123 4567",
    dob: date = date(1990, 5, 17),
    key: str | None = None,
) -> Any:
    return call(
        conn,
        "book_appointment",
        p_clinic=CLINIC,
        p_slot_id=slot_id,
        p_service_code=service,
        p_patient_name=name or f"Test Patient {uuid.uuid4().hex[:6]}",
        p_patient_phone=phone,
        p_date_of_birth=dob,
        p_idempotency_key=key or uuid.uuid4().hex,
    )


def dubai_today(conn: psycopg.Connection[Any]) -> date:
    """Today in the clinic's timezone. CI runs in UTC, the clinic in UTC+4:
    for four hours a night `date.today()` would be the wrong day."""
    row = conn.execute("select (now() at time zone 'Asia/Dubai')::date").fetchone()
    assert row is not None
    today: date = row[0]
    return today


def first_slots(conn: psycopg.Connection[Any], service: str = "SV-001", days: int = 7) -> Any:
    """Free slots for `service` over the next `days` days (Dubai time)."""
    start = dubai_today(conn)
    res = call(
        conn,
        "find_available_slots",
        p_clinic=CLINIC,
        p_service_code=service,
        p_date_from=start,
        p_date_to=date.fromordinal(start.toordinal() + days),
    )
    assert res["result"] == "OK", res
    return res["slots"]
