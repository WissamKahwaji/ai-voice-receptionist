"""Typed async client for the Clinic API (the SQL functions in supabase/migrations/).

Two layers, on purpose:

  * `Transport` (a Protocol) moves one call over the wire. Production uses
    `SupabaseTransport` (HTTPS to PostgREST's /rpc). Tests swap in a fake
    that returns canned answers, so the agent's tool code runs for real
    without a network or a database. That seam is the whole reason the
    Protocol exists.
  * `ClinicAPI` is the vocabulary: one method per function, with the SQL
    parameter names (p_clinic, p_slot_id...) written down in exactly one place.

Failure policy (design doc §7.3, §15):
  * Timeout: 2 s per attempt. A voice caller is waiting in silence.
  * Retry once, but only when repeating the call is harmless. Reads are. So is
    book_appointment, *because* it carries an idempotency key, and so are
    cancel/reschedule, which are no-ops the second time. verify_caller is not
    (a retry would count a second failed attempt) and neither is take_message
    (a retry would create a duplicate ticket).
  * Network trouble and server errors become `ClinicAPIUnavailable`, which the
    tools turn into "I can't reach the booking system" instead of a guess.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Protocol

import httpx

from agent.config import Settings
from agent.embeddings import to_pgvector

logger = logging.getLogger("receptionist.clinic_api")

DEFAULT_TIMEOUT_S = 2.0


class ClinicAPIError(Exception):
    """The API could not answer. `code` is safe to log; the message may hold details."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class ClinicAPIUnavailable(ClinicAPIError):
    """Timeout, connection failure, or a 5xx: the system is down, not the request wrong."""


class Transport(Protocol):
    async def call(self, fn: str, params: dict[str, Any], *, retry: bool) -> Any: ...


class SupabaseTransport:
    """POST {SUPABASE_URL}/rest/v1/rpc/<fn> with the server-side secret key."""

    def __init__(
        self,
        base_url: str,
        secret_key: str,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._http = http or httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/rest/v1/rpc/",
            # Supabase's new secret keys (sb_secret_...) go in the apikey header.
            headers={"apikey": secret_key, "Content-Type": "application/json"},
            timeout=timeout_s,
        )

    async def call(self, fn: str, params: dict[str, Any], *, retry: bool) -> Any:
        attempts = 2 if retry else 1
        for attempt in range(1, attempts + 1):
            try:
                resp = await self._http.post(fn, json=params)
            except httpx.TransportError as exc:  # timeouts, DNS, refused connections
                logger.warning("clinic api %s attempt %d failed: %r", fn, attempt, exc)
                if attempt == attempts:
                    raise ClinicAPIUnavailable("UNAVAILABLE", type(exc).__name__) from exc
                continue
            if resp.status_code >= 500:
                logger.warning("clinic api %s attempt %d: HTTP %d", fn, attempt, resp.status_code)
                if attempt == attempts:
                    raise ClinicAPIUnavailable("UNAVAILABLE", f"HTTP {resp.status_code}")
                continue
            if resp.status_code >= 400:
                # Our bug (bad parameters, missing grant), not the caller's: never retry.
                raise ClinicAPIError("BAD_REQUEST", f"{fn}: HTTP {resp.status_code} {resp.text}")
            return resp.json()
        raise AssertionError("unreachable")  # pragma: no cover

    async def aclose(self) -> None:
        await self._http.aclose()


def _iso(d: date | str | None) -> str | None:
    return d.isoformat() if isinstance(d, date) else d


class ClinicAPI:
    """One method per Clinic API function, scoped to one clinic (ADR-012)."""

    def __init__(self, transport: Transport, clinic: str) -> None:
        self._t = transport
        self.clinic = clinic

    async def _read(self, fn: str, **params: Any) -> Any:
        return await self._t.call(fn, {"p_clinic": self.clinic, **params}, retry=True)

    # ---- reads -------------------------------------------------------------
    async def get_call_context(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._read("get_call_context")
        return result

    async def get_clinic_info(self, topic: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._read("get_clinic_info", p_topic=topic)
        return result

    async def list_services(self, category: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = await self._read("list_services", p_category=category)
        return result

    async def search_knowledge_base(
        self, query: str, embedding: list[float] | None = None
    ) -> dict[str, Any]:
        """Hybrid search of the clinic's documents; keywords only when embedding is None."""
        result: dict[str, Any] = await self._read(
            "search_knowledge_base",
            p_query=query,
            p_embedding=None if embedding is None else to_pgvector(embedding),
        )
        return result

    async def find_available_slots(
        self,
        service_code: str,
        date_from: date | str,
        date_to: date | str | None = None,
        dentist_id: str | None = None,
        time_of_day: str | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self._read(
            "find_available_slots",
            p_service_code=service_code,
            p_date_from=_iso(date_from),
            p_date_to=_iso(date_to),
            p_dentist_id=dentist_id,
            p_time_of_day=time_of_day,
        )
        return result

    async def lookup_appointments(self, patient_token: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._read(
            "lookup_appointments", p_patient_token=patient_token
        )
        return result

    # ---- writes ------------------------------------------------------------
    async def book_appointment(
        self,
        *,
        slot_id: str,
        service_code: str,
        patient_name: str,
        patient_phone: str,
        date_of_birth: date | str,
        idempotency_key: str,
        call_id: str | None,
    ) -> dict[str, Any]:
        params = {
            "p_clinic": self.clinic,
            "p_slot_id": slot_id,
            "p_service_code": service_code,
            "p_patient_name": patient_name,
            "p_patient_phone": patient_phone,
            "p_date_of_birth": _iso(date_of_birth),
            "p_idempotency_key": idempotency_key,
            "p_call_id": call_id,
        }
        # Safe to retry ONLY because of the idempotency key.
        result: dict[str, Any] = await self._t.call("book_appointment", params, retry=True)
        return result

    async def verify_caller(self, phone: str, date_of_birth: date | str) -> dict[str, Any]:
        params = {"p_clinic": self.clinic, "p_phone": phone, "p_date_of_birth": _iso(date_of_birth)}
        result: dict[str, Any] = await self._t.call("verify_caller", params, retry=False)
        return result

    async def cancel_appointment(self, patient_token: str, appointment_id: str) -> dict[str, Any]:
        params = {
            "p_clinic": self.clinic,
            "p_patient_token": patient_token,
            "p_appointment_id": appointment_id,
        }
        result: dict[str, Any] = await self._t.call("cancel_appointment", params, retry=True)
        return result

    async def reschedule_appointment(
        self, patient_token: str, appointment_id: str, new_slot_id: str
    ) -> dict[str, Any]:
        params = {
            "p_clinic": self.clinic,
            "p_patient_token": patient_token,
            "p_appointment_id": appointment_id,
            "p_new_slot_id": new_slot_id,
        }
        result: dict[str, Any] = await self._t.call("reschedule_appointment", params, retry=True)
        return result

    async def take_message(
        self,
        *,
        kind: str,
        reason: str,
        summary: str,
        callback_number: str,
        call_id: str | None,
    ) -> dict[str, Any]:
        params = {
            "p_clinic": self.clinic,
            "p_kind": kind,
            "p_reason": reason,
            "p_summary": summary,
            "p_callback_number": callback_number,
            "p_call_id": call_id,
        }
        result: dict[str, Any] = await self._t.call("take_message", params, retry=False)
        return result

    async def start_call(
        self, channel: str, caller_number: str | None = None, room: str | None = None
    ) -> tuple[str, bool]:
        """(call_id, over_limit): over_limit when this caller ID already started 5
        calls in the last hour (migration 20261211000000)."""
        params = {
            "p_clinic": self.clinic,
            "p_channel": channel,
            "p_caller_number": caller_number,
            "p_room": room,
        }
        result = await self._t.call("start_call", params, retry=False)
        return str(result["call_id"]), bool(result.get("over_limit", False))

    async def end_call(
        self,
        call_id: str,
        outcome: str,
        turns: int,
        usage: dict[str, Any] | None,
        cost_usd: float | None,
        prompt_version: str,
    ) -> dict[str, Any]:
        params = {
            "p_clinic": self.clinic,
            "p_call_id": call_id,
            "p_outcome": outcome,
            "p_turns": turns,
            "p_usage": usage,
            "p_cost_usd": cost_usd,
            "p_prompt_version": prompt_version,
        }
        # Safe to retry: the function only writes the first time.
        result: dict[str, Any] = await self._t.call("end_call", params, retry=True)
        return result


def build_clinic_api(settings: Settings) -> tuple[ClinicAPI, SupabaseTransport]:
    """The production client, from settings. Returns the transport too, to close it."""
    if settings.supabase_url is None or settings.supabase_secret_key is None:
        missing = ", ".join(settings.missing("supabase_url", "supabase_secret_key"))
        raise RuntimeError(f"missing settings: {missing} (see docs/SETUP.md)")
    transport = SupabaseTransport(
        str(settings.supabase_url), settings.supabase_secret_key.get_secret_value()
    )
    return ClinicAPI(transport, settings.clinic_external_id), transport
