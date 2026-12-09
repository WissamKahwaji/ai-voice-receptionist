"""The LLM chain: order, and Gemini accepting tool calls that Groq made."""

from __future__ import annotations

from typing import Any

import pytest
from livekit.agents import inference, llm
from livekit.plugins import google
from pydantic import SecretStr

from agent.config import Settings
from agent.llm import FOREIGN_TOOL_CALL_SIGNATURE, GeminiFallback, build_llm


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "groq_api_key": SecretStr("test-groq"),
        "google_api_key": SecretStr("test-google"),
        "livekit_api_key": None,  # no LiveKit credentials unless a test adds them
        "livekit_api_secret": None,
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


def test_livekit_inference_leads_when_livekit_credentials_exist() -> None:
    # Groq's free tier allows 8K tokens/min per model and a voice turn sends ~5K, so the
    # Build plan's LiveKit Inference credit carries the call; Groq and Gemini back it up.
    model = build_llm(
        _settings(livekit_api_key=SecretStr("APIkey"), livekit_api_secret=SecretStr("s" * 32))
    )
    assert isinstance(model, llm.FallbackAdapter)
    first = model._llm_instances[0]
    assert isinstance(first, inference.LLM)
    assert first.model == "openai/gpt-oss-120b"
    assert [m.model for m in model._llm_instances[1:]] == [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "gemini-3.8-flash",
    ]


def test_inference_can_be_switched_off() -> None:
    model = build_llm(
        _settings(
            livekit_api_key=SecretStr("APIkey"),
            livekit_api_secret=SecretStr("s" * 32),
            inference_llm_model="",
        )
    )
    assert isinstance(model, llm.FallbackAdapter)
    assert not any(isinstance(m, inference.LLM) for m in model._llm_instances)


def test_groq_gets_the_history_without_another_providers_tags() -> None:
    # Phase 5 check: Inference timed out, and both Groq backups refused the history
    # because Inference's replies carry extra_content. The caller heard silence.
    from livekit.agents import llm
    from livekit.agents.llm._provider_format.openai import to_chat_ctx

    from agent.llm import without_provider_tags

    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="hi")
    msg = ctx.add_message(role="assistant", content="hello")
    msg.extra = {"livekit": "{'inference_deployment': 'standard_groq'}"}
    messages, _ = to_chat_ctx(without_provider_tags(ctx))
    assert all("extra_content" not in m for m in messages)
    assert msg.extra  # the shared history keeps the tag for Inference
