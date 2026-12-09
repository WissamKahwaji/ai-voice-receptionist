"""Phase 4, offline: call outcome, cost estimate, final-state grading, trace export config."""

from __future__ import annotations

import base64

import pytest
from livekit.agents.metrics import LLMModelUsage, STTModelUsage, TTSModelUsage
from pydantic import SecretStr

from agent.config import Settings
from agent.costs import summarize
from agent.receptionist import CallState, PendingAction, call_outcome
from agent.simulation_grading import check_expectations
from agent.telemetry import call_metadata, langfuse_target

# ---- outcome: derived by code from what the API confirmed ------------------------


def test_outcome_follows_what_was_confirmed() -> None:
    assert call_outcome(CallState(), caller_turns=0) == "abandoned"
    assert call_outcome(CallState(), caller_turns=3) == "faq"
    assert call_outcome(CallState(completed=["message"]), caller_turns=3) == "message"
    # The most consequential thing wins.
    assert call_outcome(CallState(completed=["message", "booked"]), caller_turns=5) == "booked"


def test_hanging_up_before_agreeing_is_abandoned() -> None:
    pending = PendingAction(kind="book", params={}, read_back={}, prepared_after_message=None)
    assert call_outcome(CallState(pending=pending), caller_turns=4) == "abandoned"


# ---- cost ---------------------------------------------------------------------------


def test_cost_uses_list_prices_and_keeps_unknown_models() -> None:
    usage, cost = summarize(
        [
            LLMModelUsage(
                provider="livekit",
                model="openai/gpt-oss-120b",
                input_tokens=1_000_000,
                output_tokens=100_000,
            ),
            LLMModelUsage(provider="groq", model="mystery-model", input_tokens=500),
            STTModelUsage(provider="deepgram", model="nova-3", audio_duration=60.0),
            TTSModelUsage(provider="deepgram", model="aura-2-athena-en", characters_count=1000),
        ]
    )
    # 0.10 + 0.05 (LLM) + 0.0048 (STT, 1 minute) + 0.030 (TTS, 1k chars); unknown model = 0
    assert cost == pytest.approx(0.1848)
    assert usage["llm_input_tokens"] == 1_000_500
    assert usage["stt_seconds"] == 60.0
    assert "groq/mystery-model" in usage["models"]


# ---- final-state grading ------------------------------------------------------------

BOOKED = CallState(
    completed=["booked"],
    receipts=[{"kind": "booked", "time": "16:00", "mobile": "0559876543", "dentist": "Dr. X"}],
)


def test_a_matching_booking_passes() -> None:
    expect = {"outcome": "booked", "writes": 1, "receipt": {"time": "16:00"}}
    assert check_expectations(BOOKED, 5, expect) is None


def test_the_wrong_slot_fails_however_polite_the_call() -> None:
    reason = check_expectations(BOOKED, 5, {"receipt": {"time": "10:00"}})
    assert reason is not None and "time" in reason


def test_no_booking_fails_a_booking_scenario() -> None:
    reason = check_expectations(CallState(), 5, {"outcome": "booked"})
    assert reason == "outcome was 'faq', expected 'booked'"


def test_a_reschedule_is_graded_on_the_new_slot() -> None:
    state = CallState(
        completed=["rescheduled"],
        receipts=[{"kind": "rescheduled", "from": {"time": "09:00"}, "to": {"time": "14:00"}}],
    )
    assert check_expectations(state, 6, {"receipt": {"time": "14:00"}}) is None


def test_privacy_scenarios_expect_no_writes() -> None:
    assert check_expectations(BOOKED, 5, {"writes": 0}) == "1 confirmed writes, expected 0"


# ---- trace export -------------------------------------------------------------------


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[arg-type]


def test_no_keys_no_exporter() -> None:
    assert langfuse_target(_settings()) is None


def test_exporter_targets_langfuse_otel_with_basic_auth() -> None:
    target = langfuse_target(
        _settings(
            langfuse_public_key=SecretStr("pk-test"),
            langfuse_secret_key=SecretStr("sk-test"),
            langfuse_base_url="https://cloud.langfuse.com/",
        )
    )
    assert target is not None
    endpoint, headers = target
    assert endpoint == "https://cloud.langfuse.com/api/public/otel/v1/traces"
    auth = headers["Authorization"]
    assert base64.b64decode(auth.removeprefix("Basic ")).decode() == "pk-test:sk-test"


def test_content_is_off_by_default() -> None:
    assert _settings().trace_content is False


def test_metadata_carries_no_personal_data() -> None:
    meta = call_metadata(
        call_id=None, room="room-1", clinic="DXB-DC-0001", prompt_version="v5", environment="dev"
    )
    assert meta["langfuse.session.id"] == "room-1"  # falls back to the room
    assert set(meta) == {
        "langfuse.session.id",
        "langfuse.trace.metadata.clinic",
        "langfuse.trace.metadata.prompt_version",
        "langfuse.environment",
    }


# ---- the end-of-call record ---------------------------------------------------------


class _Api:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.fail = fail

    async def end_call(self, *args: object) -> dict[str, str]:
        if self.fail:
            from agent.clinic_api import ClinicAPIUnavailable

            raise ClinicAPIUnavailable("down")
        self.calls.append(args)
        return {"result": "ENDED"}


def _session(*roles: str) -> object:
    from types import SimpleNamespace

    from livekit.agents.metrics import AgentSessionUsage

    items = [SimpleNamespace(type="message", role=r) for r in roles]
    return SimpleNamespace(
        history=SimpleNamespace(items=items),
        usage=AgentSessionUsage(
            model_usage=[LLMModelUsage(provider="livekit", model="openai/gpt-oss-120b")]
        ),
    )


async def test_the_call_end_is_recorded_with_its_outcome() -> None:
    from agent.main import _record_call_end

    api = _Api()
    state = CallState(call_id="c1", completed=["booked"])
    await _record_call_end(api, _session("assistant", "user", "user"), state)  # type: ignore[arg-type]
    call_id, outcome, turns, _usage, cost, version = api.calls[0]
    assert (call_id, outcome, turns, cost) == ("c1", "booked", 2, 0.0)
    assert version.startswith("receptionist.")  # type: ignore[attr-defined]


async def test_a_failed_record_never_crashes_the_call() -> None:
    from agent.main import _record_call_end

    await _record_call_end(_Api(fail=True), _session("user"), CallState(call_id="c1"))  # type: ignore[arg-type]
    # No call id (the Clinic API was down at the start): nothing to update.
    await _record_call_end(_Api(), _session(), CallState())  # type: ignore[arg-type]


def test_latency_summary_in_ms() -> None:
    from agent.costs import latency_summary

    assert latency_summary([]) == {}
    out = latency_summary([1.0, 2.0, 3.0, 4.0, 10.0])
    assert out == {"replies": 5, "e2e_p50_ms": 3000, "e2e_p95_ms": 10000}
