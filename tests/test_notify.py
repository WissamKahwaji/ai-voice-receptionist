"""Staff alerts: sent once, never block or crash a call, and say what staff need."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from agent.notify import StaffAlert, StaffNotifier

ALERT = StaffAlert(
    ticket="A1B2C3",
    kind="emergency",
    reason="severe toothache",
    summary="Swollen cheek since this morning, wants the earliest visit.",
    callback_number="+971501234567",
    clinic_name="Pearl Coast Dental",
    created_at=datetime(2026, 12, 9, 10, 30, tzinfo=UTC),
)


def _notifier(handler: httpx.MockTransport) -> StaffNotifier:
    return StaffNotifier("re_test", "desk@example.com", http=httpx.AsyncClient(transport=handler))


async def test_the_email_has_what_staff_need_and_an_urgent_subject() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "em_1"})

    assert await _notifier(httpx.MockTransport(handler)).send(ALERT)
    body = json.loads(sent[0].content)
    assert body["to"] == ["desk@example.com"]
    assert body["subject"].startswith("URGENT: Call back +971501234567")
    assert "14:30" in body["text"]  # Dubai time, not UTC
    assert "close_handoff('A1B2C3')" in body["text"]
    assert sent[0].headers["Idempotency-Key"] == "handoff-A1B2C3"


async def test_a_server_error_is_retried_once_and_a_bad_key_is_not() -> None:
    codes = iter([503, 200])
    calls: list[int] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(next(codes))

    assert await _notifier(httpx.MockTransport(flaky)).send(ALERT)
    assert len(calls) == 2

    calls.clear()

    def refused(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(403)

    assert not await _notifier(httpx.MockTransport(refused)).send(ALERT)
    assert len(calls) == 1


async def test_a_network_failure_never_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    assert not await _notifier(httpx.MockTransport(down)).send(ALERT)


@pytest.mark.parametrize("kind", ["message"])
def test_a_normal_message_is_not_marked_urgent(kind: str) -> None:
    alert = StaffAlert(**{**ALERT.__dict__, "kind": kind})
    assert not alert.subject().startswith("URGENT")
