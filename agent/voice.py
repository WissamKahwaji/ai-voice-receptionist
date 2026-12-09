"""The ears and the voice: everything Phase 2 adds around the Phase 1 brain.

    caller audio -> VAD -> turn detector -> Deepgram Nova-3 (STT)
                 -> Groq LLM (agent/llm.py) -> agent/speech.py -> Deepgram Aura-2 (TTS)

Choices (plan docs/plans/phase-2-voice-over-webrtc.md, design doc §5):
  * Deepgram via its own plugin and our key (ADR-003/005): our $200 credit,
    not LiveKit Inference's $2.50 a month.
  * Turn detection: LiveKit's multimodal turn detector. It hears *how* the
    caller speaks and reads the agent's last question, so "my number is 050..."
    followed by a pause isn't cut off. It runs on LiveKit Inference, free for
    agents deployed to LiveKit Cloud; if that's unreachable it falls back to a
    small local model by itself.
  * VAD: the framework's built-in Silero (tiny, CPU, ships inside the SDK).
  * Interruptions (design §5.2): the caller must speak for 0.5 s to stop the
    agent, so a cough or "mm-hm" doesn't; after a false interruption the agent
    resumes. These are the SDK's defaults, written out so they're visible.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from livekit.agents import TurnHandlingOptions, inference
from livekit.plugins import deepgram

from agent.config import Settings

KEYTERMS_FILE = Path(__file__).with_name("keyterms.json")


class VoiceNotConfigured(RuntimeError):
    pass


@cache
def keyterms(clinic_id: str) -> list[str]:
    """Words Deepgram should listen for: dentists, services, insurers (ingest/keyterms.py)."""
    data: dict[str, list[str]] = json.loads(KEYTERMS_FILE.read_text(encoding="utf-8"))
    return data.get(clinic_id, [])


def _deepgram_key(settings: Settings) -> str:
    if settings.deepgram_api_key is None:
        raise VoiceNotConfigured("DEEPGRAM_API_KEY is not set (see docs/SETUP.md)")
    return settings.deepgram_api_key.get_secret_value()


def build_stt(settings: Settings) -> deepgram.STT:
    return deepgram.STT(
        model=settings.deepgram_stt_model,
        language=settings.deepgram_stt_language,
        api_key=_deepgram_key(settings),
        keyterm=keyterms(settings.clinic_external_id),
        smart_format=True,
        # "zero five six two..." -> "0562...". smart_format alone left live
        # transcripts as words (no_delay=True doesn't wait for the whole number),
        # and the LLM then turned ten spoken digits into eleven. Digits in, digits
        # copied; never ask a language model to transcribe numbers.
        numerals=True,
        # Opt out of Deepgram training on our callers' audio (design §14).
        mip_opt_out=True,
    )


def build_tts(settings: Settings) -> deepgram.TTS:
    return deepgram.TTS(
        model=settings.deepgram_tts_model,
        api_key=_deepgram_key(settings),
        mip_opt_out=True,
    )


def turn_handling() -> TurnHandlingOptions:
    return TurnHandlingOptions(
        turn_detection=inference.TurnDetector(),
        interruption={"min_duration": 0.5, "resume_false_interruption": True},
        # Off: preemptive generation starts the LLM before the turn is confirmed and
        # retries up to 3 times per turn. Each request is ~5K tokens and Groq's free
        # tier allows 8K tokens/min per model, so the discarded guesses used up the
        # budget the real replies needed (9 s waits in the first cloud call).
        # Turn it back on once the LLM has headroom: it saves 100-300 ms a turn.
        preemptive_generation={"enabled": False},
    )


def voice_session_kwargs(settings: Settings) -> dict[str, Any]:
    """The AgentSession arguments that give the brain ears and a voice."""
    return {
        "stt": build_stt(settings),
        "tts": build_tts(settings),
        "turn_handling": turn_handling(),
    }
