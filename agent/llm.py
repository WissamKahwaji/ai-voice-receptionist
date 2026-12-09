"""Which language model the receptionist thinks with (ADR-004).

Groq first (fast time-to-first-token, generous free tier), then a second Groq
model, then Gemini Flash. The FallbackAdapter switches per request, so a rate
limit or an outage at one provider costs a caller a slightly slower reply
instead of a dead line. Groq's free-tier limits are per model, so the second
Groq model brings its own daily token budget.

All are cloud free tiers; no local models (a project rule).
"""

from __future__ import annotations

from typing import Any

from livekit.agents import inference, llm
from livekit.plugins import google, groq

from agent.config import Settings

# Gemini 3 rejects a function call in the history that carries no "thought
# signature" (an opaque token Gemini attaches to the tool calls *it* makes).
# After a fallback, the earlier tool calls were made by Groq and have none.
# Google documents this value for exactly that case: history that came from
# another model. https://ai.google.dev/gemini-api/docs/thought-signatures
FOREIGN_TOOL_CALL_SIGNATURE = b"skip_thought_signature_validator"


class LLMNotConfigured(RuntimeError):
    pass


class GeminiFallback(google.LLM):
    """Gemini that accepts a conversation whose earlier tool calls came from Groq."""

    def chat(self, *, chat_ctx: llm.ChatContext, **kwargs: Any) -> Any:
        # The plugin keeps Gemini's own signatures in this dict, keyed by
        # call id, and adds them to the request. We only fill in the gaps.
        signatures: dict[str, bytes] = self._thought_signatures
        for item in chat_ctx.items:
            if item.type == "function_call" and item.call_id not in signatures:
                signatures[item.call_id] = FOREIGN_TOOL_CALL_SIGNATURE
        return super().chat(chat_ctx=chat_ctx, **kwargs)


class GroqBackup(groq.LLM):
    """Groq that accepts a conversation another provider has already answered in.

    LiveKit Inference tags its replies (item.extra["livekit"]), and the plugin
    sends that tag as "extra_content", which Groq rejects with a 400. So when
    Inference timed out mid-call, the Groq backups failed too and the caller got
    silence (found in a Phase 5 check). Groq gets a copy without the tags; the
    shared history keeps them for Inference's next turn.
    """

    def chat(self, *, chat_ctx: llm.ChatContext, **kwargs: Any) -> Any:
        return super().chat(chat_ctx=without_provider_tags(chat_ctx), **kwargs)


def without_provider_tags(chat_ctx: llm.ChatContext) -> llm.ChatContext:
    items = [
        item.model_copy(update={"extra": {}}) if getattr(item, "extra", None) else item
        for item in chat_ctx.items
    ]
    return llm.ChatContext(items)


def build_llm(settings: Settings) -> llm.LLM[Any]:
    if settings.groq_api_key is None:
        raise LLMNotConfigured("GROQ_API_KEY is not set (see docs/SETUP.md)")
    groq_key = settings.groq_api_key.get_secret_value()
    chain: list[llm.LLM[Any]] = []
    if (
        settings.inference_llm_model
        and settings.livekit_api_key is not None
        and settings.livekit_api_secret is not None
    ):
        chain.append(
            inference.LLM(
                model=settings.inference_llm_model,
                api_key=settings.livekit_api_key.get_secret_value(),
                api_secret=settings.livekit_api_secret.get_secret_value(),
                # A receptionist turn needs little thinking; less reasoning is
                # less silence before the caller hears an answer.
                reasoning="low",
            )
        )
    chain.append(GroqBackup(model=settings.groq_model, api_key=groq_key))
    if settings.groq_fallback_model and settings.groq_fallback_model != settings.groq_model:
        chain.append(GroqBackup(model=settings.groq_fallback_model, api_key=groq_key))
    if settings.google_api_key is not None:
        chain.append(
            GeminiFallback(
                model=settings.gemini_model,
                api_key=settings.google_api_key.get_secret_value(),
            )
        )
    if len(chain) == 1:
        return chain[0]
    # attempt_timeout: if a model hasn't answered in 5 s, a caller is already
    # sitting in silence; move on rather than wait longer.
    return llm.FallbackAdapter(chain, attempt_timeout=5.0)
