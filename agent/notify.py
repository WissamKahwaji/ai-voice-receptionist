"""Tell clinic staff about a message the moment it's saved (Phase 6, plan D5).

Before this, a message left by a caller sat in the handoffs table until someone
happened to look. Now take_message emails the front desk right after the write.

Design choices:
  * The database row is the record; the email is only a nudge. If the email
    fails, the message is still saved (status 'open'), and the failure is logged.
  * Sent in the background: the caller never waits for an email provider.
  * Plain text, no links with tokens. It contains the callback number and the
    caller's request, so it goes only to the configured staff address.
  * Resend's free tier (3,000 emails a month). Without a verified domain, Resend
    sends only from onboarding@resend.dev to the account's own address, which is
    enough for a demo where the account owner plays the front desk.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from agent.config import Settings

logger = logging.getLogger("notify")

RESEND_URL = "https://api.resend.com/emails"
DUBAI = ZoneInfo("Asia/Dubai")


@dataclass(frozen=True)
class StaffAlert:
    ticket: str
    kind: str  # "message" or "emergency"
    reason: str
    summary: str
    callback_number: str
    clinic_name: str
    created_at: datetime

    def subject(self) -> str:
        urgent = "URGENT: " if self.kind == "emergency" else ""
        return f"{urgent}Call back {self.callback_number} ({self.reason}) [{self.ticket}]"

    def body(self) -> str:
        when = self.created_at.astimezone(DUBAI).strftime("%A %d %B, %H:%M")
        return (
            f"A caller left a message for {self.clinic_name} at {when} (Dubai time).\n\n"
            f"Call back: {self.callback_number}\n"
            f"Reason: {self.reason}\n"
            f"What they need: {self.summary}\n\n"
            f"Ticket: {self.ticket}\n"
            "When it's handled, mark it done in Supabase (SQL editor):\n"
            f"  select public.close_handoff('{self.ticket}');\n"
        )


class StaffNotifier:
    """Sends staff alerts through Resend. Never raises into a call."""

    def __init__(self, api_key: str, to: str, http: httpx.AsyncClient | None = None) -> None:
        self._key = api_key
        self._to = to
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        self._tasks: set[asyncio.Task[bool]] = set()

    def send_soon(self, alert: StaffAlert) -> None:
        """Send in the background; the caller doesn't wait for it."""
        task = asyncio.create_task(self.send(alert))
        self._tasks.add(task)  # keep a reference, or the task can be garbage-collected
        task.add_done_callback(self._tasks.discard)

    async def send(self, alert: StaffAlert, attempts: int = 2) -> bool:
        payload: dict[str, Any] = {
            "from": "Clinic receptionist <onboarding@resend.dev>",
            "to": [self._to],
            "subject": alert.subject(),
            "text": alert.body(),
        }
        for attempt in range(1, attempts + 1):
            try:
                resp = await self._http.post(
                    RESEND_URL,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self._key}",
                        # Resend sends a retried request with the same key only once.
                        "Idempotency-Key": f"handoff-{alert.ticket}",
                    },
                )
            except httpx.TransportError as exc:
                logger.warning("staff alert attempt %d failed: %s", attempt, type(exc).__name__)
                continue
            if resp.status_code < 300:
                logger.info("staff alert sent", extra={"ticket": alert.ticket})
                return True
            # 4xx won't get better on retry (bad key, unverified recipient).
            logger.error("staff alert refused: HTTP %d", resp.status_code)
            if resp.status_code < 500:
                return False
        return False

    async def aclose(self) -> None:
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=10)
        await self._http.aclose()


def build_notifier(settings: Settings) -> StaffNotifier | None:
    if settings.resend_api_key is None or not settings.staff_alert_email:
        return None
    return StaffNotifier(settings.resend_api_key.get_secret_value(), settings.staff_alert_email)
