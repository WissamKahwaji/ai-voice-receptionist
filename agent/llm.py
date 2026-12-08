"""Which language model the receptionist thinks with (ADR-004).

Groq first (fast time-to-first-token, generous free tier), Gemini Flash as an
automatic fallback when Groq errors, times out or rate-limits us. The
FallbackAdapter switches per request, so one bad minute at Groq costs a
caller a slightly slower reply instead of a dead line.

Both are cloud free tiers; no local models (a project rule).
"""

from __future__ import annotations

from typing import Any

from livekit.agents import llm
from livekit.plugins import google, groq

from agent.config import Settings


class LLMNotConfigured(RuntimeError):
    pass


def build_llm(settings: Settings) -> llm.LLM[Any]:
    if settings.groq_api_key is None:
        raise LLMNotConfigured("GROQ_API_KEY is not set (see docs/SETUP.md)")
    primary = groq.LLM(
        model=settings.groq_model,
        api_key=settings.groq_api_key.get_secret_value(),
    )
    if settings.google_api_key is None:
        return primary
    fallback = google.LLM(
        model=settings.gemini_model,
        api_key=settings.google_api_key.get_secret_value(),
    )
    # attempt_timeout: if Groq hasn't answered in 5 s, a caller is already
    # sitting in silence; move on to Gemini rather than wait longer.
    return llm.FallbackAdapter([primary, fallback], attempt_timeout=5.0)
