"""Booking, identity, and managing appointments: the writes, where bugs cost the most."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import psycopg
import pytest

from tests.db.helpers import CLINIC, book, call, first_slots

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- booking


def test_book_happy_path(conn: psycopg.Connection[Any]) -> None:
    slot = first_slots(conn)[0]
    res = book(conn, slot["slot_id"], name="  Sara   Al Mansoori ", phone="+971 50 111 2222")
    assert res["result"] == "BOOKED"
    assert res["replayed"] is False
    assert (res["date"], res["time"], res["dentist_id"]) == (
        slot["date"],
        slot["time"],
        slot["dentist_id"],
    )
    patient = conn.execute(
        "select full_name, phone_e164 from patients where id ="
        " (select patient_id from appointments where id = %s)",
        (res["appointment_id"],),
    ).fetchone()
    assert patient == ("Sara Al Mansoori", "+971501112222")  # tidied + E.164


def test_booked_slot_disappears_from_availability(conn: psycopg.Connection[Any]) -> None:
    slot = first_slots(conn)[0]
    book(conn, slot["slot_id"])
    assert slot["slot_id"] not in {s["slot_id"] for s in first_slots(conn)}


def test_same_idempotency_key_returns_the_same_booking(conn: psycopg.Connection[Any]) -> None:
    """The agent framework may retry a tool call after a timeout. A retry must not book twice."""
    slot = first_slots(conn)[0]
    first = book(conn, slot["slot_id"], key="call-1:intent-1")
    again = book(conn, slot["slot_id"], key="call-1:intent-1")
    assert again["result"] == "BOOKED"
    assert again["replayed"] is True
    assert again["appointment_id"] == first["appointment_id"]
    row = conn.execute(
        "select count(*) from appointments where idempotency_key = 'call-1:intent-1'"
    ).fetchone()
    assert row == (1,)


def test_taken_slot_returns_alternatives(conn: psycopg.Connection[Any]) -> None:
    slot = first_slots(conn)[0]
    book(conn, slot["slot_id"])
    res = book(conn, slot["slot_id"])  # a different caller, a different key
    assert res["error"] == "SLOT_TAKEN"
    assert 1 <= len(res["alternatives"]) <= 3
    assert slot["slot_id"] not in {a["slot_id"] for a in res["alternatives"]}


@pytest.mark.parametrize(
    "slot_id",
    [
        "DR-01_20261209T0300",  # 3 AM: outside every schedule
        "DR-01_20261209T0907",  # off the 15-minute grid
        "DR-03_20261209T1000",  # DR-03 doesn't do new-patient exams (SV-001)
        "DR-01_20200101T1000",  # the past
        "DR-01_20261399T9999",  # not a date at all
        "free text the model made up",
    ],
)
def test_invented_slots_are_rejected(conn: psycopg.Connection[Any], slot_id: str) -> None:
    assert book(conn, slot_id)["error"] == "INVALID_SLOT"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"phone": "12345"}, "INVALID_PHONE"),
        ({"name": "A"}, "INVALID_NAME"),
        ({"dob": date(2999, 1, 1)}, "INVALID_DATE_OF_BIRTH"),
        ({"service": "SV-011"}, "NOT_BOOKABLE_BY_PHONE"),
    ],
)
def test_bad_details_are_rejected_before_writing(
    conn: psycopg.Connection[Any], kwargs: dict[str, Any], error: str
) -> None:
    slot = first_slots(conn)[0]
    before = conn.execute("select count(*) from appointments").fetchone()
    assert book(conn, slot["slot_id"], **kwargs)["error"] == error
    assert conn.execute("select count(*) from appointments").fetchone() == before


# --------------------------------------------------------------------------- identity


def _verify(conn: psycopg.Connection[Any], phone: str, dob: date) -> Any:
    return call(conn, "verify_caller", p_clinic=CLINIC, p_phone=phone, p_date_of_birth=dob)


def test_verify_needs_phone_and_birth_date(conn: psycopg.Connection[Any]) -> None:
    phone = f"050 {uuid.uuid4().int % 10_000_000:07d}"
    book(conn, first_slots(conn)[0]["slot_id"], name="Omar Khalid", phone=phone)

    wrong = _verify(conn, phone, date(1991, 1, 1))
    assert wrong == {"verified": False, "reason": "NO_MATCH", "attempts_left": 2}

    ok = _verify(conn, phone, date(1990, 5, 17))
    assert ok["verified"] is True
    assert ok["first_names"] == ["Omar"]
    assert len(ok["patient_token"]) == 64
    # Only the hash is stored: a leaked table hands out no live tokens.
    stored = conn.execute("select count(*) from patient_sessions where token_hash = %s",
                          (ok["patient_token"],)).fetchone()  # fmt: skip
    assert stored == (0,)


def test_unknown_phone_looks_the_same_as_wrong_birth_date(conn: psycopg.Connection[Any]) -> None:
    """Otherwise the tool tells strangers who is a patient here."""
    res = _verify(conn, "050 000 0001", date(1990, 5, 17))
    assert res == {"verified": False, "reason": "NO_MATCH", "attempts_left": 2}


def test_three_failures_lock_the_phone(conn: psycopg.Connection[Any]) -> None:
    phone = "050 999 0001"
    book(conn, first_slots(conn)[0]["slot_id"], phone=phone)
    for _ in range(3):
        assert _verify(conn, phone, date(2000, 1, 1))["verified"] is False
    # Even the right answer is refused now: guessing has to stop, not just slow down.
    locked = _verify(conn, phone, date(1990, 5, 17))
    assert locked["reason"] == "LOCKED"


def _verified_booking(conn: psycopg.Connection[Any], slot_index: int = 0) -> tuple[str, Any]:
    phone = f"052 {uuid.uuid4().int % 10_000_000:07d}"
    appt = book(conn, first_slots(conn)[slot_index]["slot_id"], phone=phone)
    token = _verify(conn, phone, date(1990, 5, 17))["patient_token"]
    return token, appt


def test_lookup_needs_a_valid_token(conn: psycopg.Connection[Any]) -> None:
    token, appt = _verified_booking(conn)
    found = call(conn, "lookup_appointments", p_clinic=CLINIC, p_patient_token=token)
    assert [a["appointment_id"] for a in found["appointments"]] == [appt["appointment_id"]]

    bad = call(conn, "lookup_appointments", p_clinic=CLINIC, p_patient_token="guess")
    assert bad == {"error": "NOT_VERIFIED"}


def test_expired_token_is_refused(conn: psycopg.Connection[Any]) -> None:
    token, _ = _verified_booking(conn)
    conn.execute("update patient_sessions set expires_at = now() - interval '1 second'")
    res = call(conn, "lookup_appointments", p_clinic=CLINIC, p_patient_token=token)
    assert res == {"error": "NOT_VERIFIED"}


def test_cannot_touch_someone_elses_appointment(conn: psycopg.Connection[Any]) -> None:
    my_token, _ = _verified_booking(conn, 0)
    _, their_appt = _verified_booking(conn, 1)
    res = call(
        conn,
        "cancel_appointment",
        p_clinic=CLINIC,
        p_patient_token=my_token,
        p_appointment_id=their_appt["appointment_id"],
    )
    assert res == {"error": "APPOINTMENT_NOT_FOUND"}  # indistinguishable from "doesn't exist"


# --------------------------------------------------------------------------- manage


def test_cancel_frees_the_slot_and_is_idempotent(conn: psycopg.Connection[Any]) -> None:
    token, appt = _verified_booking(conn, -1)  # the last offer is days away: no late fee
    args = {
        "p_clinic": CLINIC,
        "p_patient_token": token,
        "p_appointment_id": appt["appointment_id"],
    }
    first = call(conn, "cancel_appointment", **args)
    assert first["result"] == "CANCELLED"
    assert first["already_cancelled"] is False
    assert first["late_change_fee_aed"] is None  # more than 24 h ahead

    again = call(conn, "cancel_appointment", **args)
    assert again["already_cancelled"] is True

    slot_id = (
        f"{appt['dentist_id']}_{appt['date'].replace('-', '')}T{appt['time'].replace(':', '')}"
    )
    assert slot_id in {s["slot_id"] for s in first_slots(conn)}


def test_late_cancellation_reports_the_fee(conn: psycopg.Connection[Any]) -> None:
    """Policy POL-CANCEL: under 24 hours' notice costs AED 150 (300 for 60+ minute visits)."""
    token, appt = _verified_booking(conn)
    conn.execute(
        "update appointments set during = tstzrange(now() + interval '3 hours',"
        " now() + interval '3 hours 30 minutes') where id = %s",
        (appt["appointment_id"],),
    )
    found = call(conn, "lookup_appointments", p_clinic=CLINIC, p_patient_token=token)
    assert found["appointments"][0]["late_change_fee_aed"] == 150  # known BEFORE confirming
    res = call(
        conn,
        "cancel_appointment",
        p_clinic=CLINIC,
        p_patient_token=token,
        p_appointment_id=appt["appointment_id"],
    )
    assert res["late_change_fee_aed"] == 150


def test_reschedule_moves_the_appointment(conn: psycopg.Connection[Any]) -> None:
    token, appt = _verified_booking(conn, 0)
    target = first_slots(conn)[-1]
    res = call(
        conn,
        "reschedule_appointment",
        p_clinic=CLINIC,
        p_patient_token=token,
        p_appointment_id=appt["appointment_id"],
        p_new_slot_id=target["slot_id"],
    )
    assert res["result"] == "RESCHEDULED"
    assert (res["date"], res["time"]) == (target["date"], target["time"])
    assert res["appointment_id"] == appt["appointment_id"]  # moved, not cancelled + rebooked


def test_reschedule_to_the_same_slot_is_a_no_op(conn: psycopg.Connection[Any]) -> None:
    token, appt = _verified_booking(conn)
    same = f"{appt['dentist_id']}_{appt['date'].replace('-', '')}T{appt['time'].replace(':', '')}"
    res = call(
        conn,
        "reschedule_appointment",
        p_clinic=CLINIC,
        p_patient_token=token,
        p_appointment_id=appt["appointment_id"],
        p_new_slot_id=same,
    )
    assert res["result"] == "RESCHEDULED"
    assert res["unchanged"] is True


def test_reschedule_into_a_taken_slot(conn: psycopg.Connection[Any]) -> None:
    token, appt = _verified_booking(conn, 0)
    taken = first_slots(conn)[1]
    book(conn, taken["slot_id"])
    res = call(
        conn,
        "reschedule_appointment",
        p_clinic=CLINIC,
        p_patient_token=token,
        p_appointment_id=appt["appointment_id"],
        p_new_slot_id=taken["slot_id"],
    )
    assert res["error"] == "SLOT_TAKEN"
    # The original appointment is untouched.
    found = call(conn, "lookup_appointments", p_clinic=CLINIC, p_patient_token=token)
    assert found["appointments"][0]["time"] == appt["time"]


# --------------------------------------------------------------------------- messages


def test_take_message_creates_a_ticket(conn: psycopg.Connection[Any]) -> None:
    res = call(
        conn,
        "take_message",
        p_clinic=CLINIC,
        p_kind="message",
        p_reason="insurance pre-approval question",
        p_summary="Caller asks whether Daman covers a crown. Wants a call back after 5 PM.",
        p_callback_number="050 123 4567",
    )
    assert res["result"] == "MESSAGE_RECORDED"
    assert len(res["ticket"]) == 6
    row = conn.execute(
        "select callback_number, kind from handoffs where callback_number = '+971501234567'"
    ).fetchone()
    assert row == ("+971501234567", "message")
