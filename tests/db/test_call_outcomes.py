"""end_call and the call_metrics view, against real Postgres."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.db.helpers import CLINIC, call

pytestmark = pytest.mark.db


def _start(conn: psycopg.Connection[Any]) -> str:
    return str(call(conn, "start_call", p_clinic=CLINIC, p_channel="webrtc")["call_id"])


def _end(conn: psycopg.Connection[Any], call_id: str, outcome: str, **kw: Any) -> Any:
    return call(
        conn, "end_call", p_clinic=CLINIC, p_call_id=call_id, p_outcome=outcome, p_turns=4, **kw
    )


def test_a_call_records_how_it_ended(conn: psycopg.Connection[Any]) -> None:
    call_id = _start(conn)
    res = _end(
        conn,
        call_id,
        "booked",
        p_usage=Jsonb({"llm_input_tokens": 1000}),
        p_cost_usd=Decimal("0.0123"),
        p_prompt_version="receptionist.v8",
    )
    assert res == {"result": "ENDED"}
    row = conn.execute(
        "select outcome, turns, usage, cost_usd, prompt_version, ended_at is not null"
        " from public.calls where id = %s",
        (call_id,),
    ).fetchone()
    assert row is not None
    assert row[:3] == ("booked", 4, {"llm_input_tokens": 1000})
    assert float(row[3]) == pytest.approx(0.0123)
    assert row[4:] == ("receptionist.v8", True)


def test_only_the_first_end_counts(conn: psycopg.Connection[Any]) -> None:
    call_id = _start(conn)
    _end(conn, call_id, "booked")
    assert _end(conn, call_id, "abandoned") == {"result": "ALREADY_ENDED"}
    row = conn.execute("select outcome from public.calls where id = %s", (call_id,)).fetchone()
    assert row == ("booked",)


def test_an_unknown_outcome_is_refused(conn: psycopg.Connection[Any]) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        _end(conn, _start(conn), "great call")


def test_metrics_count_containment_and_conversion(conn: psycopg.Connection[Any]) -> None:
    # A clean slate for today, inside the rolled-back transaction.
    conn.execute(
        "delete from public.calls where clinic_id = (select id from public.clinics"
        " where external_id = %s)",
        (CLINIC,),
    )
    for outcome in ("booked", "faq", "message", "abandoned"):
        _end(conn, _start(conn), outcome, p_cost_usd=Decimal("0.01"))
    _start(conn)  # still in progress: counted as a call, not in the rates
    row = conn.execute(
        "select calls, finished, booked, faq, to_staff, abandoned, containment,"
        " booking_conversion, total_cost_usd from public.call_metrics m"
        " join public.clinics c on c.id = m.clinic_id where c.external_id = %s",
        (CLINIC,),
    ).fetchone()
    assert row is not None
    calls, finished, booked, faq, to_staff, abandoned, containment, conversion, cost = row
    assert (calls, finished, booked, faq, to_staff, abandoned) == (5, 4, 1, 1, 1, 1)
    assert float(containment) == 0.5  # booked + faq out of 4 finished
    assert float(conversion) == pytest.approx(1 / 3, abs=0.001)  # 1 of 3 not abandoned
    assert float(cost) == pytest.approx(0.04)


def test_browser_keys_cannot_read_metrics(conn: psycopg.Connection[Any]) -> None:
    conn.execute("set local role anon")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select * from public.call_metrics")
