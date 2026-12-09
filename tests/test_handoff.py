"""transfer_to_staff: offered only with a line; a failed transfer never strands the caller."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from livekit.agents import ToolError

from agent import handoff
from agent.config import Settings
from agent.receptionist import CallState, call_outcome


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[arg-type]


def _context() -> Any:
    return SimpleNamespace(userdata=CallState(), session=SimpleNamespace(history="chat-ctx"))


def test_no_outbound_line_no_transfer_tool() -> None:
    assert handoff.build_transfer_tool(_settings()) is None
    assert handoff.build_transfer_tool(_settings(staff_transfer_number="+97142000000")) is None


async def test_a_connected_transfer_is_the_calls_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_task(**kwargs: Any) -> None:
        seen.update(kwargs)

    monkeypatch.setattr(handoff, "_warm_transfer_task", fake_task)
    tool = handoff.build_transfer_tool(
        _settings(staff_transfer_number="+97142000000", sip_outbound_trunk_id="ST_test")
    )
    assert tool is not None
    ctx = _context()
    out = json.loads(await tool(ctx, reason="billing question"))  # type: ignore[operator]
    assert out == {"status": "CONNECTED"}
    assert seen["sip_call_to"] == "+97142000000" and seen["sip_trunk_id"] == "ST_test"
    assert seen["chat_ctx"] == "chat-ctx"  # staff are briefed from the conversation
    assert call_outcome(ctx.userdata, caller_turns=3) == "handoff"


async def test_no_answer_falls_back_to_a_message(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nobody_answers(**_: Any) -> None:
        raise ToolError("ringing timeout")

    monkeypatch.setattr(handoff, "_warm_transfer_task", nobody_answers)
    tool = handoff.build_transfer_tool(
        _settings(staff_transfer_number="+97142000000", sip_outbound_trunk_id="ST_test")
    )
    assert tool is not None
    ctx = _context()
    out = json.loads(await tool(ctx, reason="billing question"))  # type: ignore[operator]
    assert out["status"] == "NO_ANSWER" and "take_message" in out["next"]
    assert ctx.userdata.completed == []
