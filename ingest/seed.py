"""Load the synthetic dataset into Postgres: validate first, then write.

    uv run python -m ingest.seed --dry-run     # validate only, no database (CI runs this)
    uv run python -m ingest.seed               # validate + load into SUPABASE_DB_URL

What gets loaded:
  * all 300 clinics from data/raw/ (operational columns -> clinics, clinic_hours,
    clinic_insurers; analytics columns -> clinic_metrics_monthly)
  * the flagship clinic's details from data/knowledge_base/structured/
    (services + prices, dentists, schedules, who performs what) and its exact
    facts per topic (location, payment, policies...) -> clinic_facts
KB chunks are *not* loaded here: they need embeddings, which is Phase 3.

Design choices worth noticing:
  * Idempotent: every write is an upsert keyed on a stable external id, and
    child rows (hours, schedules) are replaced per parent. Run it twice and
    you get the same database, not duplicates. That makes it safe to re-run
    after fixing data, and safe for CI.
  * One transaction: either everything loads or nothing does. No half-seeded
    database to debug.
  * Validation runs before the connection opens, so --dry-run needs no secrets.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from ingest.validation import (
    LANGUAGE_CODES,
    ClinicRecord,
    Issue,
    Severity,
    ValidationResult,
    parse_schedule,
    validate_clinics,
    validate_services,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "data"
FLAGSHIP_ID = "DXB-DC-0001"
# The CSV is a single monthly snapshot. We store it as a dated month so the
# analytics table can hold a time series later without a schema change.
DEFAULT_SNAPSHOT_MONTH = date(2026, 11, 1)


# --------------------------------------------------------------------------- read


def read_csv(data_dir: Path) -> list[dict[str, str]]:
    with (data_dir / "raw" / "dubai_dental_clinics.csv").open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_kb(data_dir: Path) -> dict[str, Any]:
    folder = data_dir / "knowledge_base" / "structured"
    return {
        name: json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("clinic", "doctors", "services", "insurance", "policies")
    }


def validate_all(data_dir: Path) -> tuple[ValidationResult, dict[str, Any]]:
    result = validate_clinics(read_csv(data_dir))
    kb = read_kb(data_dir)
    providers = {d["doctor_id"] for d in kb["doctors"]["doctors"]}
    services, issues = validate_services(kb["services"]["services"], providers)
    result.issues.extend(issues)
    kb["valid_services"] = services
    for d in kb["doctors"]["doctors"]:
        try:
            d["parsed_schedule"] = parse_schedule(d["schedule"])
        except ValueError as exc:
            result.issues.append(Issue(Severity.REJECT, d["doctor_id"], "schedule", str(exc)))
            d["parsed_schedule"] = None
    if not any(c.external_id == FLAGSHIP_ID for c in result.clinics):
        result.issues.append(
            Issue(Severity.REJECT, FLAGSHIP_ID, "clinic", "flagship clinic missing or rejected")
        )
    return result, kb


def print_report(result: ValidationResult) -> None:
    print(f"Clinics accepted: {len(result.clinics)}")
    print(f"Rejected: {len(result.rejected)}   Flagged for review: {len(result.flagged)}")
    by_field = Counter((i.severity.value, i.field) for i in result.issues)
    for (sev, fld), n in sorted(by_field.items()):
        print(f"  {sev:6} {fld:24} x{n}")
    print("\nDetails:")
    for i in result.issues:
        print(f"  [{i.severity.value}] {i.record} {i.field}: {i.message}")


# --------------------------------------------------------------------------- write


def _fetch_id(cur: Any) -> Any:
    row = cur.fetchone()
    if row is None:
        raise RuntimeError("expected a row from RETURNING id")
    return row[0]


# Why batches: the loader runs from a laptop in Dubai against a database in
# Ireland, so every statement pays a ~100-250 ms network round trip. The old
# loader sent ~15 statements per clinic, one at a time: 300 clinics took ~20
# minutes, almost all of it waiting on the network. Now each table gets ONE
# executemany(), which psycopg sends as a pipeline (many statements, one round
# trip), and deletes use `= any(array)`. Same SQL, same transaction, ~100x fewer
# round trips. Rule of thumb: over a network, count round trips, not rows.

CLINIC_COLUMNS = (
    "external_id", "name", "clinic_type", "area", "lat", "lng", "price_level", "rating",
    "review_count", "chairs", "year_opened", "dha_license_no", "emergency_service",
    "online_booking", "avg_consultation_fee_aed", "languages",
)  # fmt: skip


def _upsert_clinics(cur: Any, clinics: list[ClinicRecord]) -> dict[str, Any]:
    """Upsert every clinic in one pipelined batch. Returns external_id -> uuid."""
    from psycopg import sql

    # Column names come from our own code, but we still quote them with
    # sql.Identifier instead of f-strings: building SQL by string formatting is
    # how injection bugs start, so we never do it, even when it looks safe.
    query = sql.SQL(
        "insert into clinics ({cols}) values ({vals}) "
        "on conflict (external_id) do update set {updates} returning external_id, id"
    ).format(
        cols=sql.SQL(", ").join(map(sql.Identifier, CLINIC_COLUMNS)),
        vals=sql.SQL(", ").join(sql.Placeholder() * len(CLINIC_COLUMNS)),
        updates=sql.SQL(", ").join(
            sql.SQL("{c} = excluded.{c}").format(c=sql.Identifier(col))
            for col in CLINIC_COLUMNS
            if col != "external_id"
        ),
    )
    cur.executemany(
        query, [[c.operational[col] for col in CLINIC_COLUMNS] for c in clinics], returning=True
    )
    ids: dict[str, Any] = {}
    while True:  # one result set per row sent
        ext, cid = cur.fetchone()
        ids[ext] = cid
        if not cur.nextset():
            break
    return ids


def _load_clinics(
    cur: Any, clinics: list[ClinicRecord], month: date, insurer_ids: dict[str, Any]
) -> dict[str, Any]:
    ids = _upsert_clinics(cur, clinics)
    all_ids = list(ids.values())

    # Child rows are *replaced* per clinic (delete + insert), which is what
    # makes a re-run converge to the file's contents instead of accumulating.
    cur.execute("delete from clinic_hours where clinic_id = any(%s)", (all_ids,))
    cur.executemany(
        "insert into clinic_hours (clinic_id, weekday, open_time, close_time)"
        " values (%s, %s, %s, %s)",
        [
            (ids[c.external_id], dow, s.open_time, s.close_time)
            for c in clinics
            for dow, spans in c.hours.items()
            for s in spans
        ],
    )

    cur.execute("delete from clinic_insurers where clinic_id = any(%s)", (all_ids,))
    cur.executemany(
        "insert into clinic_insurers (clinic_id, insurer_id) values (%s, %s)",
        [(ids[c.external_id], insurer_ids[name]) for c in clinics for name in c.insurers],
    )

    cur.executemany(
        "insert into clinic_metrics_monthly (clinic_id, month, revenue_aed, operating_cost_aed,"
        " monthly_inbound_calls, missed_call_rate_pct, no_show_rate_pct)"
        " values (%s, %s, %s, %s, %s, %s, %s)"
        " on conflict (clinic_id, month) do update set"
        " revenue_aed = excluded.revenue_aed, operating_cost_aed = excluded.operating_cost_aed,"
        " monthly_inbound_calls = excluded.monthly_inbound_calls,"
        " missed_call_rate_pct = excluded.missed_call_rate_pct,"
        " no_show_rate_pct = excluded.no_show_rate_pct",
        [
            (
                ids[c.external_id],
                month,
                c.metrics["revenue_aed"],
                c.metrics["operating_cost_aed"],
                c.metrics["monthly_inbound_calls"],
                c.metrics["missed_call_rate_pct"],
                c.metrics["no_show_rate_pct"],
            )
            for c in clinics
        ],
    )
    return ids


def _load_flagship(cur: Any, clinic_id: Any, kb: dict[str, Any]) -> None:
    info = kb["clinic"]["clinic"]
    addr = info["address"]
    phone = info["contact"]["phone"].replace(" ", "")
    cur.execute(
        "update clinics set address = %s, phone_e164 = %s where id = %s",
        (f"{addr['line1']}, {addr['area']}, {addr['city']}", phone, clinic_id),
    )

    dentist_ids: dict[str, Any] = {}
    for d in kb["doctors"]["doctors"]:
        if d["parsed_schedule"] is None:
            continue
        cur.execute(
            "insert into dentists (clinic_id, external_id, full_name, title, specialty, gender,"
            " languages) values (%s, %s, %s, %s, %s, %s, %s)"
            " on conflict (clinic_id, external_id) do update set full_name = excluded.full_name,"
            " title = excluded.title, specialty = excluded.specialty, gender = excluded.gender,"
            " languages = excluded.languages returning id",
            (
                clinic_id,
                d["doctor_id"],
                d["name"],
                d["title"],
                d["specialty"],
                d["gender"],
                [LANGUAGE_CODES.get(lang, lang.lower()) for lang in d["languages"]],
            ),
        )
        dentist_id = _fetch_id(cur)
        dentist_ids[d["doctor_id"]] = dentist_id
        cur.execute("delete from dentist_schedules where dentist_id = %s", (dentist_id,))
        for dow, spans in d["parsed_schedule"].items():
            for s in spans:
                cur.execute(
                    "insert into dentist_schedules (dentist_id, weekday, start_time, end_time)"
                    " values (%s, %s, %s, %s)",
                    (dentist_id, dow, s.open_time, s.close_time),
                )

    for s in kb["valid_services"]:
        cur.execute(
            "insert into services (code, name, name_ar, category) values (%s, %s, %s, %s)"
            " on conflict (code) do update set name = excluded.name, name_ar = excluded.name_ar,"
            " category = excluded.category returning id",
            (s["service_id"], s["name"], s.get("name_ar"), s["category"]),
        )
        service_id = _fetch_id(cur)
        cur.execute(
            "insert into clinic_services (clinic_id, service_id, duration_min, price_min_aed,"
            " price_max_aed, price_unit, bookable_by_ai) values (%s, %s, %s, %s, %s, %s, %s)"
            " on conflict (clinic_id, service_id) do update set"
            " duration_min = excluded.duration_min, price_min_aed = excluded.price_min_aed,"
            " price_max_aed = excluded.price_max_aed, price_unit = excluded.price_unit,"
            " bookable_by_ai = excluded.bookable_by_ai returning id",
            (
                clinic_id,
                service_id,
                s["duration_min"],
                s["price_aed_from"],
                s["price_aed_to"],
                s["price_unit"],
                s["bookable_directly"],
            ),
        )
        clinic_service_id = _fetch_id(cur)
        cur.execute(
            "delete from clinic_service_providers where clinic_service_id = %s",
            (clinic_service_id,),
        )
        for pid in s["provider_ids"]:
            if pid in dentist_ids:
                cur.execute(
                    "insert into clinic_service_providers (clinic_service_id, dentist_id)"
                    " values (%s, %s)",
                    (clinic_service_id, dentist_ids[pid]),
                )

    # Insurers the flagship knows about but does NOT bill directly.
    for name in kb["insurance"].get("not_accepted_for_direct_billing", []):
        cur.execute(
            "insert into insurers (name) values (%s) on conflict (name) do update"
            " set name = excluded.name returning id",
            (name,),
        )
        insurer_id = _fetch_id(cur)
        cur.execute(
            "insert into clinic_insurers (clinic_id, insurer_id, direct_billing)"
            " values (%s, %s, false) on conflict do nothing",
            (clinic_id, insurer_id),
        )


def clinic_facts(kb: dict[str, Any]) -> dict[str, Any]:
    """The flagship's exact facts, one document per topic, for get_clinic_info.

    These answer questions that have one right answer (where do I park? do you
    take Apple Pay?), so they live in a table behind a tool, not in RAG (ADR-009).
    A pure function: easy to unit test, and the DB code below stays dumb.
    """
    info = kb["clinic"]["clinic"]
    pol = {p["policy_id"]: p["text"] for p in kb["policies"]["policies"]}
    addr, contact, here = info["address"], info["contact"], info["getting_here"]
    hours = kb["clinic"]["hours"]
    return {
        "location": {
            "address": f"{addr['line1']}, {addr['area']}, {addr['city']}",
            "landmark": addr["landmark"],
            "parking": here["parking"],
            "metro": here["metro"],
            "taxi": here["taxi"],
            "accessibility": here["accessibility"],
        },
        "contact": {
            "phone": contact["phone"],
            "whatsapp": contact["whatsapp"],
            "email": contact["email"],
            "website": contact["website"],
            "after_hours_emergency_line": contact["emergency_after_hours"],
        },
        # Notes only: the hours themselves are rows in clinic_hours.
        "hours": {
            "notes": hours["notes"],
            "ramadan": hours["ramadan"],
            "public_holidays": hours["public_holidays"],
        },
        "insurance": {"notes": kb["insurance"]["notes"]},
        "payment": {"policy": pol["POL-PAY"]},
        "price_policy": {"policy": pol["POL-QUOTE"], "vat": kb["services"]["vat_note"]},
        "cancellation_policy": {"policy": pol["POL-CANCEL"], "late_arrival": pol["POL-LATE"]},
        "booking_requirements": {"policy": pol["POL-BOOK"], "children": pol["POL-MINORS"]},
        "emergency": {
            "policy": pol["POL-EMERG"],
            "after_hours_line": contact["emergency_after_hours"],
            "knocked_out_tooth_first_aid": pol["POL-KNOCKED"],
        },
        "facilities": {"facilities": info["facilities"], "dental_chairs": info["dental_chairs"]},
        "languages": {"spoken_at_clinic": info["languages_spoken"]},
        "privacy": {"policy": pol["POL-PRIVACY"]},
        "complaints": {"policy": pol["POL-COMPLAINT"]},
    }


def load(db_url: str, result: ValidationResult, kb: dict[str, Any], month: date) -> None:
    import psycopg  # imported here so --dry-run works without a DB driver installed
    from psycopg.types.json import Jsonb

    with psycopg.connect(db_url) as conn, conn.cursor() as cur:  # one transaction
        names = sorted({i for c in result.clinics for i in c.insurers})
        cur.execute(
            "insert into insurers (name) select unnest(%s::text[]) on conflict (name)"
            " do update set name = excluded.name returning name, id",
            (names,),
        )
        insurer_ids: dict[str, Any] = dict(cur.fetchall())

        ids = _load_clinics(cur, result.clinics, month, insurer_ids)
        flagship_id = ids.get(FLAGSHIP_ID)
        if flagship_id is not None:
            _load_flagship(cur, flagship_id, kb)
            cur.executemany(
                "insert into clinic_facts (clinic_id, topic, facts) values (%s, %s, %s)"
                " on conflict (clinic_id, topic) do update"
                " set facts = excluded.facts, updated_at = now()",
                [(flagship_id, t, Jsonb(f)) for t, f in clinic_facts(kb).items()],
            )
        cur.execute("select count(*) from clinics")
        total = _fetch_id(cur)
    print(f"\nLoaded. clinics table now has {total} rows.")


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="validate only, no database")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument(
        "--snapshot-month",
        type=date.fromisoformat,
        default=DEFAULT_SNAPSHOT_MONTH,
        help="month the CSV metrics describe (first day, YYYY-MM-01)",
    )
    parser.add_argument("--quiet", action="store_true", help="summary only, no per-row details")
    args = parser.parse_args(argv)

    result, kb = validate_all(args.data_dir)
    if args.quiet:
        print(f"Clinics accepted: {len(result.clinics)}")
        print(f"Rejected: {len(result.rejected)}   Flagged for review: {len(result.flagged)}")
    else:
        print_report(result)

    if any(i.record == FLAGSHIP_ID and i.severity is Severity.REJECT for i in result.issues):
        print("\nERROR: the flagship clinic failed validation; refusing to load.", file=sys.stderr)
        return 1
    if args.dry_run:
        print("\nDry run: nothing written.")
        return 0

    from agent.config import get_settings

    settings = get_settings()
    if settings.supabase_db_url is None:
        print("ERROR: SUPABASE_DB_URL is not set (see docs/SETUP.md).", file=sys.stderr)
        return 1
    load(settings.supabase_db_url.get_secret_value(), result, kb, args.snapshot_month)
    return 0


if __name__ == "__main__":
    sys.exit(main())
