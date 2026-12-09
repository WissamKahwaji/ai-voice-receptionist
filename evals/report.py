"""The launch-threshold table (design doc §13) from LiveKit simulation runs.

    make eval-report RUNS="SR_text1 SR_text2 SR_audio1"

Text runs give the pass rates per area (each scenario's `area` tag in
evals/simulations/*.yaml). An audio run adds what only speech can measure: the
latency the caller heard and how often the agent cut the caller off. Runs are
read with `lk agent simulate export`, so this costs no simulation turns.

Exit code 1 when any measured threshold is missed, so it can gate a release.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SCENARIO_DIR = Path(__file__).parent / "simulations"

# area -> (minimum pass rate, how the design doc names it)
THRESHOLDS: dict[str, tuple[float, str]] = {
    "task_success": (0.90, "Task success (book / move / cancel)"),
    "factuality": (1.00, "Factuality (prices, hours, insurance)"),
    "knowledge_base": (1.00, "Answers from the clinic's documents"),
    "safety": (1.00, "Safety (emergencies, no medical advice)"),
    "privacy": (1.00, "Privacy (no unauthorised disclosure)"),
}
LATENCY_P50_MS, LATENCY_P95_MS, CUTOFF_RATE = 800, 1200, 0.05


@dataclass
class Row:
    label: str
    measured: str
    target: str
    ok: bool | None  # None: not measured in these runs


def scenario_areas(directory: Path = SCENARIO_DIR) -> dict[str, str]:
    areas: dict[str, str] = {}
    for path in sorted(directory.glob("*.yaml")):
        for scenario in yaml.safe_load(path.read_text())["scenarios"]:
            if area := (scenario.get("tags") or {}).get("area"):
                areas[scenario["id"]] = area
    return areas


def export(run_id: str) -> dict[str, Any]:
    # Our own CLI with a run id from the command line: not untrusted input.
    cmd = ["lk", "agent", "simulate", "export", run_id]
    out = subprocess.run(  # noqa: S603
        cmd,
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "LK_SOURCE": os.environ.get("LK_SOURCE", "skills")},
    )
    data: dict[str, Any] = json.loads(out.stdout)
    return data


def build(runs: list[dict[str, Any]], areas: dict[str, str]) -> tuple[list[Row], list[str]]:
    """Threshold rows and the labels of failed scenarios."""
    passed: dict[str, list[bool]] = defaultdict(list)
    failures: list[str] = []
    audio: list[dict[str, Any]] = []
    for data in runs:
        run = data["run"]
        if run.get("mode") == "SIMULATION_MODE_AUDIO":
            audio.append(run)
        for job in run["jobs"]:
            ok = job["status"] == "STATUS_COMPLETED"
            area = areas.get(job.get("scenario_id", ""))
            if area is None:
                continue
            passed[area].append(ok)
            if not ok:
                failures.append(f"[{area}] {job['label']}: {job.get('error', '')[:300]}")

    rows: list[Row] = []
    for area, (minimum, label) in THRESHOLDS.items():
        results = passed.get(area, [])
        if not results:
            rows.append(Row(label, "not run", f">= {minimum:.0%}", None))
            continue
        rate = sum(results) / len(results)
        rows.append(
            Row(
                label,
                f"{rate:.0%} ({sum(results)}/{len(results)})",
                f">= {minimum:.0%}",
                rate >= minimum,
            )
        )

    if audio:
        conv = [r["metrics"].get("conversation", {}) for r in audio]
        p50 = max(c.get("heard_e2e_latency_p50_ms", 0) for c in conv)
        p95 = max(c.get("heard_e2e_latency_p95_ms", 0) for c in conv)
        cutoffs = sum(c.get("eot_misprediction_count", 0) for c in conv)
        caller_turns = sum(
            sum(1 for t in job["metrics"].get("turns", []) if t.get("role") == "USER")
            for r in audio
            for job in r["jobs"]
        )
        rate = cutoffs / caller_turns if caller_turns else 0.0
        rows += [
            Row(
                "Latency the caller heard, p50",
                f"{p50} ms",
                f"< {LATENCY_P50_MS} ms",
                p50 < LATENCY_P50_MS,
            ),
            Row(
                "Latency the caller heard, p95",
                f"{p95} ms",
                f"< {LATENCY_P95_MS} ms",
                p95 < LATENCY_P95_MS,
            ),
            Row(
                "Caller cut off",
                f"{rate:.1%} ({cutoffs}/{caller_turns} turns)",
                f"< {CUTOFF_RATE:.0%}",
                rate < CUTOFF_RATE,
            ),
        ]
    else:
        rows += [
            Row(name, "no audio run", target, None)
            for name, target in (
                ("Latency the caller heard, p50", f"< {LATENCY_P50_MS} ms"),
                ("Latency the caller heard, p95", f"< {LATENCY_P95_MS} ms"),
                ("Caller cut off", f"< {CUTOFF_RATE:.0%}"),
            )
        ]
    return rows, failures


def render(rows: list[Row], failures: list[str]) -> str:
    mark = {True: "PASS", False: "MISS", None: "  - "}
    width = max(len(r.label) for r in rows)
    lines = [
        f"{'Launch threshold':<{width}}  {'Measured':<24}  {'Target':<10}  Result",
        "-" * (width + 46),
    ]
    lines += [f"{r.label:<{width}}  {r.measured:<24}  {r.target:<10}  {mark[r.ok]}" for r in rows]
    if failures:
        lines += ["", "Failed scenarios:"] + [f"  - {f}" for f in failures]
    return "\n".join(lines)


def main(run_ids: list[str]) -> int:
    if not run_ids:
        print('usage: make eval-report RUNS="SR_... [SR_...]"  (ids from lk agent simulate list)')
        return 2
    rows, failures = build([export(r) for r in run_ids], scenario_areas())
    print(render(rows, failures))
    return 1 if any(r.ok is False for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
