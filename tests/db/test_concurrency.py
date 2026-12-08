"""The double-booking guarantee under real concurrency (design doc §13, ADR-008).

Twenty callers press "book" for the same slot at the same instant, each on its
own database connection (as twenty agent processes would). Exactly one may win.

Why this test exists even though the constraint "obviously" works: the classic
bug is check-then-insert ("is it free? yes -> insert"), which passes every
single-threaded test and double-books in production. Only a test with real
parallel transactions can tell the two designs apart.

Unlike the other DB tests these transactions COMMIT (a rolled-back booking
can't block anyone), so the test cleans up after itself, and it only ever
runs against the throwaway TEST_DATABASE_URL.
"""

from __future__ import annotations

import threading
import uuid
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
import pytest

from tests.db.helpers import book, first_slots

pytestmark = pytest.mark.db

CALLERS = 20


@pytest.fixture
def run_tag(db_url: str) -> Iterator[str]:
    """A unique tag for this run's rows, and cleanup of everything carrying it."""
    tag = f"race-{uuid.uuid4().hex[:8]}"
    yield tag
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("delete from appointments where idempotency_key like %s", (f"{tag}%",))
        c.execute("delete from patients where full_name like %s", (f"{tag}%",))


def _race(db_url: str, slot_id: str, keys: list[str], tag: str) -> list[Any]:
    barrier = threading.Barrier(len(keys))

    def attempt(i: int) -> Any:
        with psycopg.connect(db_url, autocommit=True) as c:
            barrier.wait()  # release all callers at once: maximum contention
            return book(c, slot_id, name=f"{tag} caller {i}", phone=f"050 000 {i:04d}", key=keys[i])

    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        return list(pool.map(attempt, range(len(keys))))


def test_twenty_callers_one_slot_exactly_one_wins(db_url: str, run_tag: str) -> None:
    with psycopg.connect(db_url) as c:
        slot_id = first_slots(c)[0]["slot_id"]

    keys = [f"{run_tag}-{i}" for i in range(CALLERS)]
    results = _race(db_url, slot_id, keys, run_tag)

    outcomes = Counter(r.get("result") or r.get("error") for r in results)
    assert outcomes == {"BOOKED": 1, "SLOT_TAKEN": CALLERS - 1}, outcomes

    with psycopg.connect(db_url) as c:
        rows = c.execute(
            "select count(*) from appointments where idempotency_key like %s and status = 'booked'",
            (f"{run_tag}%",),
        ).fetchone()
    assert rows == (1,)


def test_twenty_retries_of_one_booking_create_one_row(db_url: str, run_tag: str) -> None:
    """Same idempotency key from 20 connections (a retry storm): one row, same answer for all."""
    with psycopg.connect(db_url) as c:
        slot_id = first_slots(c)[0]["slot_id"]

    keys = [f"{run_tag}-same"] * CALLERS
    results = _race(db_url, slot_id, keys, run_tag)

    assert {r.get("result") for r in results} == {"BOOKED"}
    assert len({r["appointment_id"] for r in results}) == 1
    assert sum(not r["replayed"] for r in results) == 1  # exactly one real insert
