"""
Sanity checks for the generated data. Run after the generators:

    python data/scripts/validate_data.py

Prints a short profile of the clinic dataset (missing values, outlier candidates)
and fails loudly if the knowledge base is internally inconsistent. Treat this
like a unit test for data: cheap to run, catches mistakes before they reach the
agent.
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1]
CSV_PATH = DATA_DIR / "raw" / "dubai_dental_clinics.csv"
KB = DATA_DIR / "knowledge_base"

errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        errors.append(msg)


def num(v: str):
    return float(v) if v not in ("", None) else None


def profile_clinics() -> list[dict]:
    rows = list(csv.DictReader(CSV_PATH.open(encoding="utf-8")))
    print(f"Clinics: {len(rows)} rows, {len(rows[0])} columns")
    ids = [r["clinic_id"] for r in rows]
    check(len(ids) == len(set(ids)), "clinic_id values are not unique")

    print("\nMissing values per column:")
    for col in rows[0]:
        n = sum(1 for r in rows if r[col] == "")
        if n:
            print(f"  {col:<28} {n:>4} ({n / len(rows):.1%})")

    print("\nOutlier candidates (IQR rule, 3x fence):")
    for col in ["dental_chairs", "review_count", "monthly_revenue_aed", "monthly_operating_cost_aed",
                "year_opened", "missed_call_rate_pct", "avg_consultation_fee_aed"]:
        vals = [num(r[col]) for r in rows if r[col] != ""]
        q1, _, q3 = statistics.quantiles(vals, n=4)
        lo, hi = q1 - 3 * (q3 - q1), q3 + 3 * (q3 - q1)
        flagged = [r["clinic_id"] for r in rows if r[col] != "" and not lo <= num(r[col]) <= hi]
        if flagged:
            print(f"  {col:<28} {', '.join(flagged)}")

    bad_pct = [r["clinic_id"] for r in rows if r["missed_call_rate_pct"] and num(r["missed_call_rate_pct"]) > 100]
    print(f"\nRule violations (expected, planted on purpose): missed_call_rate_pct > 100 -> {bad_pct}")
    return rows


def check_kb(rows: list[dict]) -> None:
    load = lambda name: json.loads((KB / "structured" / name).read_text(encoding="utf-8"))
    clinic, doctors = load("clinic.json"), load("doctors.json")["doctors"]
    services, insurance = load("services.json")["services"], load("insurance.json")

    doc_ids = {d["doctor_id"] for d in doctors}
    for s in services:
        check(s["price_aed_from"] <= s["price_aed_to"], f"{s['service_id']}: price range reversed")
        for p in s["provider_ids"]:
            check(p in doc_ids, f"{s['service_id']}: unknown provider {p}")

    # Doctors may only work while the clinic is open
    hours = clinic["hours"]["regular"]
    for d in doctors:
        for day, span in d["schedule"].items():
            start, end = span.split("-")
            o_start, o_end = hours[day].split("-")
            check(o_start <= start and end <= o_end, f"{d['doctor_id']} works {day} {span} outside clinic hours {hours[day]}")

    # The flagship row in the CSV must agree with the knowledge base
    flag = next(r for r in rows if r["clinic_id"] == clinic["clinic"]["clinic_id"])
    check(flag["clinic_name"] == clinic["clinic"]["name"], "flagship name differs between CSV and KB")
    check(flag["weekday_hours"] == hours["Saturday"], "flagship weekday hours differ between CSV and KB")
    check(flag["friday_hours"] == hours["Friday"], "flagship Friday hours differ between CSV and KB")
    check(set(flag["insurance_accepted"].split("|")) == set(insurance["direct_billing"]),
          "flagship insurers differ between CSV and KB")
    check(int(flag["dental_chairs"]) == clinic["clinic"]["dental_chairs"], "flagship chair count differs")

    chunks = [json.loads(line) for line in (KB / "kb_chunks.jsonl").open(encoding="utf-8")]
    check(len({c["chunk_id"] for c in chunks}) == len(chunks), "duplicate chunk_id in kb_chunks.jsonl")
    longest = max(len(c["text"]) for c in chunks)
    check(longest < 1500, f"a chunk is {longest} characters; keep chunks small for retrieval")
    langs = {c["language"] for c in chunks}
    print(f"\nKnowledge base: {len(services)} services, {len(doctors)} clinicians, {len(chunks)} chunks, "
          f"languages {sorted(langs)}, longest chunk {longest} chars")


def main() -> None:
    rows = profile_clinics()
    check_kb(rows)
    if errors:
        print("\nFAILED:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print("\nAll consistency checks passed.")


if __name__ == "__main__":
    main()
