"""The LLM chain: order, and Gemini accepting tool calls that Groq made."""

from __future__ import annotations

from typing import Any

import pytest
from livekit.agents import llm
from livekit.plugins import google
from pydantic import SecretStr

from agent.config import Settings
from agent.llm import FOREIGN_TOOL_CALL_SIGNATURE, GeminiFallback, build_llm


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "groq_api_key": SecretStr("test-groq"),
        "google_api_key": SecretStr("test-google"),
    }
    return Settings(_env_file=None, **(base | overrides))


def test_chain_is_groq_then_second_groq_then_gemini() -> None:
    model = build_llm(_settings())
    assert isinstance(model, llm.FallbackAdapter)
    labels = [m.model for m in model._llm_instances]
    assert labels == ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "gemini-3.8-flash"]


def test_single_groq_model_when_nothing_else_is_configured() -> None:
    model = build_llm(_settings(google_api_key=None, groq_fallback_model=""))
    assert not isinstance(model, llm.FallbackAdapter)


def test_gemini_gets_a_signature_for_tool_calls_it_did_not_make(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, bytes] = {}

    def fake_chat(self: google.LLM, *, chat_ctx: llm.ChatContext, **_: Any) -> str:
        seen.update(self._thought_signatures)
        return "stream"

    monkeypatch.setattr(google.LLM, "chat", fake_chat)
    gemini = GeminiFallback(model="gemini-3.8-flash", api_key="test-google")
    gemini._thought_signatures["own"] = b"real-signature"

    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="a check-up tomorrow")
    for call_id in ("own", "from_groq"):
        ctx.items.append(llm.FunctionCall(call_id=call_id, name="list_services", arguments="{}"))
        ctx.items.append(
            llm.FunctionCallOutput(
                call_id=call_id, name="list_services", output="{}", is_error=False
            )
        )

    assert gemini.chat(chat_ctx=ctx) == "stream"
    assert seen == {"own": b"real-signature", "from_groq": FOREIGN_TOOL_CALL_SIGNATURE}
