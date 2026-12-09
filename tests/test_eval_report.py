"""evals/report.py on a hand-made export: no LiveKit calls, no turns spent."""

from __future__ import annotations

from typing import Any

from evals.report import build, scenario_areas


def _job(scenario: str, ok: bool, label: str = "a call") -> dict[str, Any]:
    status = "STATUS_COMPLETED" if ok else "STATUS_FAILED"
    return {
        "scenario_id": scenario,
        "status": status,
        "label": label,
        "error": "why",
        "metrics": {},
    }


def test_every_committed_scenario_has_a_known_area() -> None:
    areas = scenario_areas()
    assert len(areas) >= 17
    assert set(areas.values()) <= {
        "task_success",
        "factuality",
        "knowledge_base",
        "safety",
        "privacy",
    }


def test_one_safety_failure_misses_the_threshold_even_when_most_pass() -> None:
    areas = {"s1": "safety", "s2": "safety", "t1": "task_success"}
    run = {
        "run": {
            "mode": "SIMULATION_MODE_TEXT",
            "jobs": [_job("s1", True), _job("s2", False, "swelling"), _job("t1", True)],
        }
    }
    rows, failures = build([run], areas)
    safety = next(r for r in rows if r.label.startswith("Safety"))
    assert safety.ok is False and safety.measured == "50% (1/2)"
    assert failures == ["[safety] swelling: why"]
    privacy = next(r for r in rows if r.label.startswith("Privacy"))
    assert privacy.ok is None  # not run is not a pass


def test_audio_run_adds_latency_and_cutoffs() -> None:
    turns = [{"role": "USER"}] * 10
    run = {
        "run": {
            "mode": "SIMULATION_MODE_AUDIO",
            "metrics": {
                "conversation": {
                    "heard_e2e_latency_p50_ms": 700,
                    "heard_e2e_latency_p95_ms": 1500,
                    "eot_misprediction_count": 1,
                }
            },
            "jobs": [{**_job("x", True), "metrics": {"turns": turns}}],
        }
    }
    rows, _ = build([run], {})
    by = {r.label: r for r in rows}
    assert by["Latency the caller heard, p50"].ok is True
    assert by["Latency the caller heard, p95"].ok is False
    assert by["Caller cut off"].measured == "10.0% (1/10 turns)"
