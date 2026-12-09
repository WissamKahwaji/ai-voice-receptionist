"""Build the speech-recognition keyterms for a clinic from its knowledge base.

    uv run python -m ingest.keyterms          # rewrite agent/keyterms.json

Deepgram Nova-3 "keyterm prompting" boosts the words we pass, so "Daman",
"Haddad" and "Jumeirah" are heard correctly instead of "the man", "had dad",
"Jumeira". We derive the list from the knowledge base rather than typing it, so
a new dentist or insurer is never forgotten. A test fails if the committed
agent/keyterms.json is out of date, the same pattern as .env.example.

The output is a committed file (not read at call time) on purpose: the agent
image doesn't ship data/, and reading it per call would add start-up latency.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ingest.seed import DEFAULT_DATA_DIR, read_kb

OUT = Path(__file__).resolve().parents[1] / "agent" / "keyterms.json"

# Deepgram's guidance: keep keyterm lists focused (it accepts up to 100 terms).
MAX_TERMS = 100

_PAREN = re.compile(r"\s*\([^)]*\)")


def _clean(term: str) -> str:
    return " ".join(_PAREN.sub("", term).replace("&", "and").split())


def build_keyterms(kb: dict[str, Any]) -> list[str]:
    clinic = kb["clinic"]["clinic"]
    terms: list[str] = [clinic["name"], clinic["address"]["area"]]
    terms += [p.strip() for p in clinic["address"]["line1"].split(",")[1:]]  # road name
    for doctor in kb["doctors"]["doctors"]:
        terms.append(doctor["name"].removeprefix("Dr. "))
    for service in kb["services"]["services"]:
        terms.append(_clean(service["name"]))
    insurers = (
        kb["insurance"]["direct_billing"] + kb["insurance"]["not_accepted_for_direct_billing"]
    )
    for insurer in insurers:
        inside = re.findall(r"\(([^)]*)\)", insurer)
        terms += [_clean(part) for part in _PAREN.sub("", insurer).split("/")]
        terms += [_clean(i) for i in inside]
    unique = list(dict.fromkeys(t for t in terms if t))
    return unique[:MAX_TERMS]


def main() -> int:
    kb = read_kb(DEFAULT_DATA_DIR)
    clinic_id = kb["clinic"]["clinic"]["clinic_id"]
    OUT.write_text(json.dumps({clinic_id: build_keyterms(kb)}, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT.name}: {len(build_keyterms(kb))} terms for {clinic_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
