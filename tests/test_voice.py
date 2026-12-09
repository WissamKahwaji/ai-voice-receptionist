"""Voice wiring (offline: builds objects, opens no connections, spends nothing)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from livekit.agents import inference
from livekit.plugins import deepgram
from pydantic import SecretStr

from agent.clinic_api import ClinicAPI
from agent.config import Settings
from agent.receptionist import CallState, Receptionist, greeting
from agent.voice import VoiceNotConfigured, keyterms, voice_session_kwargs


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **({"deepgram_api_key": SecretStr("test-dg")} | overrides))


def test_session_gets_deepgram_ears_and_voice_and_the_turn_detector() -> None:
    kwargs = voice_session_kwargs(_settings())
    assert isinstance(kwargs["stt"], deepgram.STT)
    assert isinstance(kwargs["tts"], deepgram.TTS)
    assert kwargs["stt"].model == "nova-3"
    assert kwargs["tts"].model == "aura-2-athena-en"
    handling = kwargs["turn_handling"]
    assert isinstance(handling["turn_detection"], inference.TurnDetector)
    assert handling["interruption"]["min_duration"] == 0.5  # a cough doesn't stop the agent
    assert kwargs["stt"]._opts.numerals  # digits reach the LLM as digits, not words
    assert handling["preemptive_generation"]["enabled"] is True
    assert handling["preemptive_generation"]["preemptive_tts"] is True  # latency, Phase 5
    assert handling["endpointing"]["mode"] == "dynamic"


def test_no_deepgram_key_is_a_clear_error() -> None:
    with pytest.raises(VoiceNotConfigured, match="DEEPGRAM_API_KEY"):
        voice_session_kwargs(_settings(deepgram_api_key=None))


def test_keyterms_are_per_clinic() -> None:
    assert "Daman" in keyterms("DXB-DC-0001")
    assert keyterms("NO-SUCH-CLINIC") == []


def test_greeting_discloses_the_ai_and_names_the_clinic() -> None:
    text = greeting(CallState(clinic_name="Pearl Coast Dental Clinic"))
    assert "Pearl Coast Dental Clinic" in text
    assert "AI assistant" in text
    assert "recorded" in text


async def test_greeting_is_spoken_by_code_and_cannot_be_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said: list[tuple[str, dict[str, Any]]] = []
    fake = SimpleNamespace(
        userdata=CallState(clinic_name="Pearl Coast Dental Clinic"),
        say=lambda text, **kw: said.append((text, kw)),
        generate_reply=lambda **kw: pytest.fail("the greeting must not cost an LLM call"),
    )
    monkeypatch.setattr(Receptionist, "session", property(lambda self: fake))
    agent = Receptionist(ClinicAPI(SimpleNamespace(), "DXB-DC-0001"), "instructions")
    await agent.on_enter()
    assert said == [(greeting(fake.userdata), {"allow_interruptions": False})]


def test_a_simulation_never_reaches_the_real_clinic_data(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent.main import _clinic_api
    from agent.sql_transport import SqlTransport

    sim_ctx: Any = SimpleNamespace(simulation_context=lambda: object())
    monkeypatch.delenv("SIMULATION_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="refusing"):
        _clinic_api(sim_ctx, _settings())

    monkeypatch.setenv("SIMULATION_DATABASE_URL", "postgresql://localhost:54329/app")
    _, transport = _clinic_api(sim_ctx, _settings())
    assert isinstance(transport, SqlTransport)


def test_with_livekit_keys_each_model_gets_a_backup_from_another_provider() -> None:
    from livekit.agents import stt, tts

    keys = {"livekit_api_key": SecretStr("k"), "livekit_api_secret": SecretStr("s")}
    kwargs = voice_session_kwargs(_settings(**keys))
    assert isinstance(kwargs["stt"], stt.FallbackAdapter)
    assert isinstance(kwargs["tts"], tts.FallbackAdapter)
    assert isinstance(kwargs["stt"]._stt_instances[0], deepgram.STT)  # ours first
    assert isinstance(kwargs["tts"]._tts_instances[0], deepgram.TTS)
    # Empty setting = no backup.
    plain = voice_session_kwargs(_settings(**keys, backup_stt_model="", backup_tts=""))
    assert isinstance(plain["stt"], deepgram.STT)
    assert isinstance(plain["tts"], deepgram.TTS)
