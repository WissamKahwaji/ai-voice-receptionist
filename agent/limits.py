"""Call limits (Phase 6, plan D7): no call runs forever, and silence ends politely.

Free tiers are small: 50 phone minutes and $2.50 of LiveKit Inference a month.
A forgotten line, a bored caller or a script could use them up in an afternoon.

  * Silence: after `away_seconds` with nobody speaking, the agent asks once if
    the caller is still there; if the silence continues, it says goodbye and hangs up.
  * Length: at `max_seconds` the agent says the time is up, offers a call back,
    and hangs up.

Per-caller limits (calls an hour, bookings a day) live in the database
(migration 20261211000000_phase6.sql), where a fooled model can't skip them.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from livekit.agents import AgentSession, UserStateChangedEvent

from agent.speech import Language

logger = logging.getLogger("limits")

MAX_CALL_SECONDS = 600.0  # 10 minutes: a booking takes 2 to 4
AWAY_SECONDS = 20.0

_STILL_THERE = {
    "en": "Briefly ask if the caller is still there. One short sentence.",
    "ar": "Briefly ask in Arabic if the caller is still there. One short sentence.",
}
_GOODBYE_SILENCE = {
    "en": (
        "I haven't heard anything, so I'll end the call now. Please call again any time. Goodbye."
    ),
    "ar": "ما سمعت منك شي، بسكّر المكالمة الحين. تقدر تتصل فينا أي وقت. مع السلامة.",
}
_GOODBYE_TIME = {
    "en": (
        "I'm sorry, we've reached the time limit for this call. If there's more to do, "
        "please call again, or ask me next time to take a message. Goodbye."
    ),
    "ar": (
        "آسفين، وصلنا للحد الأقصى لوقت المكالمة. "
        "إذا تحتاج شي ثاني، اتصل فينا مرة ثانية. مع السلامة."
    ),
}


TOO_MANY_CALLS = (
    "Hello, this is the clinic's AI assistant. We've had several calls from this number "
    "in the last hour, so I can't take another one right now. Please try again later. Goodbye."
)


class CallGuard:
    """Watches one call. `hang_up` ends it for everyone (deletes the room)."""

    def __init__(
        self,
        session: AgentSession[Any],
        hang_up: Callable[[], Awaitable[Any]],
        language: Callable[[], Language],
        *,
        max_seconds: float = MAX_CALL_SECONDS,
    ) -> None:
        self._session = session
        self._hang_up = hang_up
        self._language = language
        self._max_seconds = max_seconds
        self._asked = False
        self._ending = False
        self._tasks: set[asyncio.Task[None]] = set()
        session.on("user_state_changed", self._on_user_state)

    def start(self) -> None:
        self._spawn(self._time_limit())

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.new_state == "speaking":
            self._asked = False  # they're back: the next silence gets a question again
        if ev.new_state != "away" or self._ending:
            return
        if not self._asked:
            self._asked = True
            self._session.generate_reply(instructions=_STILL_THERE[self._language()])
        else:
            self._spawn(self.end("silence", _GOODBYE_SILENCE[self._language()]))

    async def _time_limit(self) -> None:
        await asyncio.sleep(self._max_seconds)
        await self.end("time limit", _GOODBYE_TIME[self._language()])

    async def end(self, reason: str, goodbye: str) -> None:
        if self._ending:
            return
        self._ending = True
        logger.info("ending the call", extra={"reason": reason})
        try:
            handle = self._session.say(goodbye, allow_interruptions=False)
            await handle.wait_for_playout()
        finally:
            await self._hang_up()

    async def aclose(self) -> None:
        for task in self._tasks:
            task.cancel()
