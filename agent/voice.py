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
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from livekit.agents import NOT_GIVEN, TurnHandlingOptions, inference, stt, tts
from livekit.plugins import deepgram

from agent.config import Settings
from agent.limits import AWAY_SECONDS
from agent.speech import Language

LanguageModels = Callable[[Language], tuple[stt.STT[Any], tts.TTS[Any]]]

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


def _inference_keys(settings: Settings) -> tuple[str, str] | None:
    if settings.livekit_api_key is None or settings.livekit_api_secret is None:
        return None
    return (
        settings.livekit_api_key.get_secret_value(),
        settings.livekit_api_secret.get_secret_value(),
    )


def build_stt(settings: Settings, language: Language = "en") -> stt.STT[Any]:
    """Deepgram with our key first; a LiveKit Inference model if it fails."""
    primary = _deepgram_stt(settings, language)
    backup_model = (
        settings.backup_arabic_stt_model if language == "ar" else settings.backup_stt_model
    )
    keys = _inference_keys(settings)
    if not backup_model or keys is None:
        return primary
    lang = settings.arabic_stt_language if language == "ar" else settings.deepgram_stt_language
    backup = inference.STT(model=backup_model, language=lang, api_key=keys[0], api_secret=keys[1])
    return stt.FallbackAdapter([primary, backup], attempt_timeout=5.0)


def _deepgram_stt(settings: Settings, language: Language) -> deepgram.STT:
    arabic = language == "ar"
    return deepgram.STT(
        model=settings.deepgram_stt_model,
        language=settings.arabic_stt_language if arabic else settings.deepgram_stt_language,
        api_key=_deepgram_key(settings),
        # The keyterms are English spellings (dentists, services, insurers).
        keyterm=[] if arabic else keyterms(settings.clinic_external_id),
        smart_format=True,
        # "zero five six two..." -> "0562...". smart_format alone left live
        # transcripts as words (no_delay=True doesn't wait for the whole number),
        # and the LLM then turned ten spoken digits into eleven. Digits in, digits
        # copied; never ask a language model to transcribe numbers.
        numerals=True,
        # Opt out of Deepgram training on our callers' audio (design §14).
        mip_opt_out=True,
    )


def build_tts(settings: Settings, language: Language = "en") -> tts.TTS[Any]:
    if language == "ar":
        return build_arabic_tts(settings)
    primary = deepgram.TTS(
        model=settings.deepgram_tts_model,
        api_key=_deepgram_key(settings),
        mip_opt_out=True,
    )
    keys = _inference_keys(settings)
    if not settings.backup_tts or keys is None:
        return primary
    model, _, voice = settings.backup_tts.partition(":")
    backup = inference.TTS(
        model=model, voice=voice, language="en", api_key=keys[0], api_secret=keys[1]
    )
    # One retry, then the backup: a caller is already waiting in silence.
    return tts.FallbackAdapter([primary, backup], max_retry_per_tts=1)


def arabic_available(settings: Settings) -> bool:
    return bool(
        settings.arabic_tts_model
        and settings.livekit_api_key is not None
        and settings.livekit_api_secret is not None
    )


def build_arabic_tts(settings: Settings) -> inference.TTS:
    if not arabic_available(settings):
        raise VoiceNotConfigured("Arabic needs ARABIC_TTS_MODEL and LIVEKIT_API_KEY/SECRET")
    if settings.livekit_api_key is None or settings.livekit_api_secret is None:  # for mypy
        raise VoiceNotConfigured("Arabic needs LIVEKIT_API_KEY/SECRET")
    # Both voices are on LiveKit Inference, so the switch happens on LiveKit's side.
    return inference.TTS(
        model=settings.arabic_tts_model,
        voice=settings.arabic_tts_voice,
        language=settings.arabic_tts_language,
        api_key=settings.livekit_api_key.get_secret_value(),
        api_secret=settings.livekit_api_secret.get_secret_value(),
        fallback=[settings.backup_arabic_tts] if settings.backup_arabic_tts else NOT_GIVEN,
    )


def language_models(settings: Settings) -> LanguageModels | None:
    """What switch_language calls: fresh ears and voice for a language, or None (no Arabic)."""
    if not arabic_available(settings):
        return None

    def models(language: Language) -> tuple[stt.STT[Any], tts.TTS[Any]]:
        return build_stt(settings, language), build_tts(settings, language)

    return models


def turn_handling() -> TurnHandlingOptions:
    return TurnHandlingOptions(
        turn_detection=inference.TurnDetector(),
        interruption={"min_duration": 0.5, "resume_false_interruption": True},
        # Start the LLM on the interim transcript when the turn is probably over;
        # thrown away if the caller keeps talking. Saves 100-300 ms a turn. It was
        # off while Groq's free 8K tokens/min was the primary LLM (discarded ~5K-token
        # guesses starved real replies); LiveKit Inference has no per-minute cap.
        # Phase 4 measured 2.4 s heard latency (p50): about 0.35 s of it is TTS
        # starting, so the voice is also prepared early; a discarded guess only costs
        # TTS characters (Deepgram credit), never a wrong word, since it's dropped
        # unless the turn is confirmed.
        preemptive_generation={"enabled": True, "preemptive_tts": True},
        # "dynamic" learns this caller's pauses instead of always waiting the same
        # 0.5 s. Phase 4 measured 0 cut-offs in 32 caller turns, so there is room.
        endpointing={"mode": "dynamic", "min_delay": 0.4, "max_delay": 3.0},
    )


def voice_session_kwargs(settings: Settings) -> dict[str, Any]:
    """The AgentSession arguments that give the brain ears and a voice."""
    return {
        "stt": build_stt(settings),
        "tts": build_tts(settings),
        "turn_handling": turn_handling(),
        # After this much silence the caller counts as "away" (agent/limits.py).
        "user_away_timeout": AWAY_SECONDS,
    }
