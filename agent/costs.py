"""What a call cost, estimated from the session's own usage counters.

The SDK counts usage per model (session.usage): LLM tokens, STT audio seconds,
TTS characters. Multiplying by list prices gives an estimate good enough to
compare calls and spot a runaway one. It is not an invoice: free tiers,
credits and discounts aren't modelled, and prices change. When one does,
change it here; calls already stored keep the estimate they were given.

List prices, checked 2026-12-09:
  * LiveKit Inference openai/gpt-oss-120b: $0.10 per million input tokens,
    $0.50 per million output tokens (LiveKit pricing page)
  * Deepgram Nova-3 streaming, monolingual: $0.0048 per minute (deepgram.com/pricing)
  * Deepgram Aura-2: $0.030 per 1,000 characters (deepgram.com/pricing)
A model not listed here counts as $0, and its usage is still stored.
"""

from __future__ import annotations

from typing import Any

from livekit.agents.metrics import LLMModelUsage, ModelUsage, STTModelUsage, TTSModelUsage

# USD per million tokens (input, output), by model name as the SDK reports it.
LLM_PER_MTOK: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (0.10, 0.50),
}
STT_PER_MIN = {"nova-3": 0.0048}
TTS_PER_KCHAR = {"aura-2-athena-en": 0.030}


def _price(table: dict[str, Any], model: str) -> Any:
    """Match 'nova-3' to 'nova-3-general' and 'openai/gpt-oss-120b' to 'gpt-oss-120b'."""
    for name, price in table.items():
        if name in model or model in name:
            return price
    return None


def summarize(usages: list[ModelUsage]) -> tuple[dict[str, Any], float]:
    """Totals for the calls table, and the estimated cost in USD."""
    totals = {
        "llm_input_tokens": 0,
        "llm_output_tokens": 0,
        "stt_seconds": 0.0,
        "tts_characters": 0,
    }
    cost = 0.0
    models: list[str] = []
    for u in usages:
        models.append(f"{u.provider}/{u.model}" if u.provider else u.model)
        if isinstance(u, LLMModelUsage):
            totals["llm_input_tokens"] += u.input_tokens
            totals["llm_output_tokens"] += u.output_tokens
            if price := _price(LLM_PER_MTOK, u.model):
                cost += (u.input_tokens * price[0] + u.output_tokens * price[1]) / 1e6
        elif isinstance(u, STTModelUsage):
            totals["stt_seconds"] += u.audio_duration
            if price := _price(STT_PER_MIN, u.model):
                cost += u.audio_duration / 60 * price
        elif isinstance(u, TTSModelUsage):
            totals["tts_characters"] += u.characters_count
            if price := _price(TTS_PER_KCHAR, u.model):
                cost += u.characters_count / 1000 * price
    totals["stt_seconds"] = round(totals["stt_seconds"], 1)
    return {**totals, "models": sorted(set(models))}, round(cost, 6)


def latency_summary(latencies: list[float]) -> dict[str, Any]:
    """p50/p95 reply latency in ms (nearest rank), for comparing phone and browser calls."""
    if not latencies:
        return {}
    ordered = sorted(latencies)

    def rank(q: float) -> int:
        return round(
            ordered[min(len(ordered) - 1, max(0, round(q * len(ordered) + 0.5) - 1))] * 1000
        )

    return {"replies": len(ordered), "e2e_p50_ms": rank(0.5), "e2e_p95_ms": rank(0.95)}
