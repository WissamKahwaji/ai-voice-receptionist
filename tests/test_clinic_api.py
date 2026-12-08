"""The Clinic API client's failure policy, with a fake HTTP server (no network).

What we pin down here is *when* the client retries, because getting it wrong
is expensive in both directions: retrying a non-idempotent call creates
duplicates; not retrying a safe one turns a blip into "the system is down".
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from agent.clinic_api import ClinicAPI, ClinicAPIError, ClinicAPIUnavailable, SupabaseTransport

Handler = Callable[[httpx.Request], httpx.Response]


def _api(handler: Handler) -> tuple[ClinicAPI, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.AsyncClient(
        base_url="https://example.supabase.co/rest/v1/rpc/",
        headers={"apikey": "sb_secret_test"},
        transport=httpx.MockTransport(record),
    )
    return ClinicAPI(SupabaseTransport("unused", "unused", http=http), "DXB-DC-0001"), seen


def _flaky(*responses: httpx.Response | Exception) -> Handler:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


async def test_posts_named_parameters_to_rpc() -> None:
    api, seen = _api(lambda r: httpx.Response(200, json={"topic": "hours", "facts": {}}))
    assert await api.get_clinic_info("hours") == {"topic": "hours", "facts": {}}
    (req,) = seen
    assert req.url.path == "/rest/v1/rpc/get_clinic_info"
    assert req.headers["apikey"] == "sb_secret_test"
    assert json.loads(req.content) == {"p_clinic": "DXB-DC-0001", "p_topic": "hours"}


async def test_reads_retry_once_after_a_blip() -> None:
    api, seen = _api(_flaky(httpx.Response(503), httpx.Response(200, json={"services": []})))
    assert await api.list_services() == {"services": []}
    assert len(seen) == 2


async def test_booking_retries_because_it_has_an_idempotency_key() -> None:
    api, seen = _api(
        _flaky(httpx.ReadTimeout("slow"), httpx.Response(200, json={"result": "BOOKED"}))
    )
    res = await api.book_appointment(
        slot_id="DR-01_20261209T1300",
        service_code="SV-001",
        patient_name="Sara Ali",
        patient_phone="0501234567",
        date_of_birth="1990-05-17",
        idempotency_key="call:1",
        call_id=None,
    )
    assert res == {"result": "BOOKED"}
    keys = {json.loads(r.content)["p_idempotency_key"] for r in seen}
    assert keys == {"call:1"}  # the retry carries the SAME key: that's what makes it safe


@pytest.mark.parametrize(
    "call",
    [
        lambda api: api.verify_caller("0501234567", "1990-05-17"),  # would count 2 failed attempts
        lambda api: api.take_message(  # would create 2 tickets
            kind="message", reason="r", summary="s", callback_number="050", call_id=None
        ),
    ],
)
async def test_non_idempotent_writes_never_retry(call: Callable[[ClinicAPI], Any]) -> None:
    api, seen = _api(_flaky(httpx.Response(503), httpx.Response(200, json={})))
    with pytest.raises(ClinicAPIUnavailable):
        await call(api)
    assert len(seen) == 1


async def test_client_errors_are_our_bug_and_not_retried() -> None:
    api, seen = _api(lambda r: httpx.Response(400, json={"message": "bad args"}))
    with pytest.raises(ClinicAPIError) as exc:
        await api.get_clinic_info("hours")
    assert exc.value.code == "BAD_REQUEST"
    assert not isinstance(exc.value, ClinicAPIUnavailable)
    assert len(seen) == 1


async def test_network_down_is_unavailable() -> None:
    api, _ = _api(_flaky(httpx.ConnectError("no route"), httpx.ConnectError("no route")))
    with pytest.raises(ClinicAPIUnavailable):
        await api.get_call_context()
