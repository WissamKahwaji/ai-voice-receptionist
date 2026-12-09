"""Call limits: silence gets one question, then a goodbye; no call outlives the cap."""

from __future__ import annotations

import asyncio
from typing import Any

from livekit.agents import UserStateChangedEvent

from agent.limits import CallGuard


class FakeSession:
    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}
        self.replies: list[str] = []
        self.said: list[str] = []

    def on(self, event: str, handler: Any) -> None:
        self.handlers[event] = handler

    def generate_reply(self, *, instructions: str) -> None:
        self.replies.append(instructions)

    def say(self, text: str, **_: Any) -> Any:
        self.said.append(text)

        class Handle:
            async def wait_for_playout(self) -> None:
                return None

        return Handle()

    def user(self, old: str, new: str) -> None:
        self.handlers["user_state_changed"](UserStateChangedEvent(old_state=old, new_state=new))


def _guard(session: FakeSession, hung_up: list[bool], language: Any = "en", **kw: Any) -> Any:
    async def hang_up() -> None:
        hung_up.append(True)

    return CallGuard(session, hang_up, lambda: language, **kw)  # type: ignore


async def test_silence_gets_one_question_then_a_goodbye() -> None:
    session, hung_up = FakeSession(), list[bool]()
    _guard(session, hung_up)
    session.user("listening", "away")
    assert len(session.replies) == 1 and not hung_up
    session.user("away", "listening")
    session.user("listening", "away")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert session.said and "end the call" in session.said[0]
    assert hung_up == [True]


async def test_speaking_again_resets_the_question() -> None:
    session, hung_up = FakeSession(), list[bool]()
    _guard(session, hung_up)
    session.user("listening", "away")
    session.user("away", "speaking")
    session.user("speaking", "away")
    assert len(session.replies) == 2 and not hung_up


async def test_the_time_limit_ends_the_call_in_the_callers_language() -> None:
    session, hung_up = FakeSession(), list[bool]()
    guard = _guard(session, hung_up, language="ar", max_seconds=0.01)
    guard.start()
    await asyncio.sleep(0.05)
    assert hung_up == [True]
    assert "مع السلامة" in session.said[0]
    await guard.end("again", "bye")  # a second ending is ignored
    assert hung_up == [True]
