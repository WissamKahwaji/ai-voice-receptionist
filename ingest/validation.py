"""Parse and validate the synthetic dataset before it touches the database.

Pure functions only (no I/O, no DB), so every rule is unit-tested in
tests/test_validation.py without a network or a database.

Two severities, matching the section 9 senior note ("the dataset has two jobs"):

  REJECT  operational data the agent would *say on a call* is wrong or unusable
          (bad clinic id, unparseable hours, a service with no duration).
          The row (or that part of it) is not loaded. A wrong fact on a call
          is worse than a missing one: the agent can say "let me check".
  FLAG    analytics data is missing or suspicious (revenue outlier, impossible
          percentage). The row loads, the bad value becomes NULL where it is
          impossible, and a human reviews the report. Analytics problems must
          never block bookings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# CSV hours cover Saturday-Thursday in one column and Friday in another.
# Weekdays use the Postgres extract(dow) convention: 0 = Sunday ... 6 = Saturday.
WEEKDAY_TO_DOW = {
    "Sunday": 0,
    "Monday": 1,
    "Tuesday": 2,
    "Wednesday": 3,
    "Thursday": 4,
    "Friday": 5,
    "Saturday": 6,
}
SAT_TO_THU = [6, 0, 1, 2, 3, 4]
FRIDAY = 5

LANGUAGE_CODES = {
    "English": "en",
    "Arabic": "ar",
    "Hindi": "hi",
    "Urdu": "ur",
    "Malayalam": "ml",
    "Tagalog": "tl",
    "Russian": "ru",
    "French": "fr",
    "Persian": "fa",
    "Spanish": "es",
    "German": "de",
    "Chinese": "zh",
}

SELF_PAY = "None (self-pay)"
CLINIC_ID_RE = re.compile(r"^DXB-DC-\d{4}$")
HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")

# Rough bounding box for Dubai. A clinic outside it is a data error
# (swapped lat/lng is the classic one).
DUBAI_LAT = (24.6, 25.5)
DUBAI_LNG = (54.8, 55.7)


class Severity(StrEnum):
    REJECT = "reject"
    FLAG = "flag"


@dataclass(frozen=True)
class Issue:
    severity: Severity
    record: str  # e.g. 'DXB-DC-0119' or 'SV-032'
    field: str
    message: str


@dataclass(frozen=True)
class Span:
    """Opening span in minutes since midnight. close may be 1440 (= '24:00')."""

    open_min: int
    close_min: int

    @staticmethod
    def _fmt(minutes: int) -> str:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    @property
    def open_time(self) -> str:
        return self._fmt(self.open_min)

    @property
    def close_time(self) -> str:
        return self._fmt(self.close_min)


@dataclass
class ClinicRecord:
    """A validated clinic, split into operational and analytics parts."""

    external_id: str
    operational: dict[str, Any]
    hours: dict[int, list[Span]]  # dow -> spans; a missing dow = closed
    hours_unknown: list[int]  # dows we could not determine (NOT the same as closed)
    insurers: list[str]
    metrics: dict[str, Any]


@dataclass
class ValidationResult:
    clinics: list[ClinicRecord] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def rejected(self) -> list[Issue]:
        return [i for i in self.issues if i.severity is Severity.REJECT]

    @property
    def flagged(self) -> list[Issue]:
        return [i for i in self.issues if i.severity is Severity.FLAG]


# --------------------------------------------------------------------------- hours


def _parse_hhmm(text: str) -> int:
    m = HHMM_RE.match(text.strip())
    if not m:
        raise ValueError(f"not HH:MM: {text!r}")
    hours, minutes = int(m.group(1)), int(m.group(2))
    if minutes > 59 or hours > 24 or (hours == 24 and minutes != 0):
        raise ValueError(f"impossible time: {text!r}")
    return hours * 60 + minutes


def parse_hours(text: str) -> list[Span]:
    """'09:00-21:00' -> one span; '09:00-12:00, 16:00-21:00' -> two; 'Closed' -> [].

    Raises ValueError on anything else, including an empty string: "unknown"
    must not silently become "closed".
    """
    text = text.strip()
    if not text:
        raise ValueError("empty hours")
    if text.lower() == "closed":
        return []
    spans: list[Span] = []
    for part in text.split(","):
        start, sep, end = part.strip().partition("-")
        if not sep:
            raise ValueError(f"not a range: {part!r}")
        span = Span(_parse_hhmm(start), _parse_hhmm(end))
        if span.close_min <= span.open_min:
            raise ValueError(f"closes before it opens: {part!r}")
        if spans and span.open_min < spans[-1].close_min:
            raise ValueError(f"overlapping spans: {text!r}")
        spans.append(span)
    return spans


# --------------------------------------------------------------------------- helpers


def _opt_int(raw: str) -> int | None:
    return int(float(raw)) if raw.strip() else None


def _opt_float(raw: str) -> float | None:
    return float(raw) if raw.strip() else None


def _split(raw: str) -> list[str]:
    return [x.strip() for x in raw.split("|") if x.strip()]


def _bool(raw: str) -> bool:
    if raw not in ("True", "False"):
        raise ValueError(f"not a boolean: {raw!r}")
    return raw == "True"


# --------------------------------------------------------------------------- clinics


def validate_clinic_row(row: dict[str, str]) -> tuple[ClinicRecord | None, list[Issue]]:
    """Validate one CSV row. Returns (record or None if rejected, issues)."""
    cid = row.get("clinic_id", "").strip()
    issues: list[Issue] = []

    def reject(fld: str, msg: str) -> tuple[None, list[Issue]]:
        issues.append(Issue(Severity.REJECT, cid or "<no id>", fld, msg))
        return None, issues

    def flag(fld: str, msg: str) -> None:
        issues.append(Issue(Severity.FLAG, cid, fld, msg))

    # ---- operational: reject on error ---------------------------------------
    if not CLINIC_ID_RE.match(cid):
        return reject("clinic_id", f"bad id {cid!r}")
    if not row.get("clinic_name", "").strip():
        return reject("clinic_name", "missing name")
    try:
        price_level = int(row["price_level"])
        chairs = int(row["dental_chairs"])
        lat, lng = float(row["latitude"]), float(row["longitude"])
        emergency = _bool(row["emergency_service"])
        online = _bool(row["online_booking"])
    except (KeyError, ValueError) as exc:
        return reject("row", f"unparseable operational field: {exc}")
    if not 1 <= price_level <= 4:
        return reject("price_level", f"{price_level} not in 1..4")
    if chairs <= 0:
        return reject("dental_chairs", f"{chairs} must be > 0")
    if not (DUBAI_LAT[0] <= lat <= DUBAI_LAT[1] and DUBAI_LNG[0] <= lng <= DUBAI_LNG[1]):
        return reject("latitude/longitude", f"({lat}, {lng}) is outside Dubai")

    hours: dict[int, list[Span]] = {}
    hours_unknown: list[int] = []
    try:
        weekday_spans = parse_hours(row["weekday_hours"])
    except ValueError as exc:
        return reject("weekday_hours", str(exc))
    for dow in SAT_TO_THU:
        if weekday_spans:
            hours[dow] = weekday_spans
    try:
        friday_spans = parse_hours(row.get("friday_hours", ""))
        if friday_spans:
            hours[FRIDAY] = friday_spans
    except ValueError as exc:
        # Unknown Friday hours: keep the clinic, but never claim "closed on Friday".
        hours_unknown.append(FRIDAY)
        flag("friday_hours", f"unknown ({exc}); agent must offer a callback, not say 'closed'")

    languages: list[str] = []
    for name in _split(row.get("languages_spoken", "")):
        code = LANGUAGE_CODES.get(name)
        if code is None:
            flag("languages_spoken", f"unknown language {name!r} skipped")
        else:
            languages.append(code)
    if not languages:
        languages = ["en"]
        flag("languages_spoken", "missing; defaulted to English")

    insurers = [i for i in _split(row.get("insurance_accepted", "")) if i != SELF_PAY]

    # ---- reviews: MNAR missingness, keep NULL --------------------------------
    rating = _opt_float(row.get("rating", ""))
    review_count = _opt_int(row.get("review_count", ""))
    if rating is not None and not 1 <= rating <= 5:
        flag("rating", f"{rating} outside 1..5; set to NULL")
        rating = None
    if rating is not None and review_count is not None and review_count < 10:
        flag("rating", f"{rating} from only {review_count} reviews; use a weighted rating")

    operational: dict[str, Any] = {
        "external_id": cid,
        "name": row["clinic_name"].strip(),
        "clinic_type": row.get("clinic_type") or None,
        "area": row.get("area") or None,
        "lat": lat,
        "lng": lng,
        "price_level": price_level,
        "rating": rating,
        "review_count": review_count,
        "chairs": chairs,
        "year_opened": _opt_int(row.get("year_opened", "")),
        "dha_license_no": row.get("dha_license_no") or None,
        "emergency_service": emergency,
        "online_booking": online,
        "avg_consultation_fee_aed": _opt_int(row.get("avg_consultation_fee_aed", "")),
        "languages": languages,
    }

    # ---- analytics: flag, never reject ---------------------------------------
    metrics: dict[str, Any] = {
        "revenue_aed": _opt_int(row.get("monthly_revenue_aed", "")),
        "operating_cost_aed": _opt_int(row.get("monthly_operating_cost_aed", "")),
        "monthly_inbound_calls": _opt_int(row.get("monthly_inbound_calls", "")),
        "missed_call_rate_pct": _opt_float(row.get("missed_call_rate_pct", "")),
        "no_show_rate_pct": _opt_float(row.get("no_show_rate_pct", "")),
    }
    for pct in ("missed_call_rate_pct", "no_show_rate_pct"):
        value = metrics[pct]
        if value is not None and not 0 <= value <= 100:
            flag(pct, f"{value} is impossible for a percentage; set to NULL")
            metrics[pct] = None

    return (
        ClinicRecord(cid, operational, hours, hours_unknown, insurers, metrics),
        issues,
    )


def flag_revenue_outliers(clinics: list[ClinicRecord], factor: float = 5.0) -> list[Issue]:
    """Flag revenue per chair far from the median.

    A per-row check can't see this: you need the whole column. It finds both
    genuine extremes and typos; only a human can tell which is which, so this
    flags and never edits.
    """
    per_chair = sorted(
        c.metrics["revenue_aed"] / c.operational["chairs"]
        for c in clinics
        if c.metrics["revenue_aed"] is not None
    )
    if not per_chair:
        return []
    median = per_chair[len(per_chair) // 2]
    issues = []
    for c in clinics:
        revenue = c.metrics["revenue_aed"]
        if revenue is None:
            continue
        ratio = (revenue / c.operational["chairs"]) / median
        if ratio > factor or ratio < 1 / factor:
            issues.append(
                Issue(
                    Severity.FLAG,
                    c.external_id,
                    "monthly_revenue_aed",
                    f"revenue per chair is {ratio:.1f}x the median; check for a typo",
                )
            )
        cost = c.metrics["operating_cost_aed"]
        if cost is not None and revenue > 0 and cost / revenue > 2:
            # Only visible as a *ratio* of two columns; each value alone looks normal.
            issues.append(
                Issue(
                    Severity.FLAG,
                    c.external_id,
                    "monthly_operating_cost_aed",
                    f"costs are {cost / revenue:.1f}x revenue; real or a data error?",
                )
            )
    return issues


def validate_clinics(rows: list[dict[str, str]]) -> ValidationResult:
    result = ValidationResult()
    seen: set[str] = set()
    for row in rows:
        record, issues = validate_clinic_row(row)
        result.issues.extend(issues)
        if record is None:
            continue
        if record.external_id in seen:
            result.issues.append(
                Issue(Severity.REJECT, record.external_id, "clinic_id", "duplicate id")
            )
            continue
        seen.add(record.external_id)
        result.clinics.append(record)
    result.issues.extend(flag_revenue_outliers(result.clinics))
    return result


# --------------------------------------------------------------------------- knowledge base


def validate_services(
    services: list[dict[str, Any]], known_providers: set[str]
) -> tuple[list[dict[str, Any]], list[Issue]]:
    """Keep only services the agent can safely book or quote."""
    ok: list[dict[str, Any]] = []
    issues: list[Issue] = []
    for s in services:
        sid = s.get("service_id", "<no id>")
        if not s.get("duration_min") or s["duration_min"] <= 0:
            issues.append(
                Issue(
                    Severity.REJECT,
                    sid,
                    "duration_min",
                    f"{s.get('name')!r} has no bookable duration (add-on?); not loaded",
                )
            )
            continue
        lo, hi = s.get("price_aed_from"), s.get("price_aed_to")
        if lo is not None and hi is not None and hi < lo:
            issues.append(Issue(Severity.REJECT, sid, "price", f"max {hi} < min {lo}"))
            continue
        unknown = set(s.get("provider_ids", [])) - known_providers
        if unknown:
            issues.append(
                Issue(Severity.REJECT, sid, "provider_ids", f"unknown providers {sorted(unknown)}")
            )
            continue
        ok.append(s)
    return ok, issues


def parse_schedule(schedule: dict[str, str]) -> dict[int, list[Span]]:
    """KB doctor schedule {'Saturday': '09:00-17:00', ...} -> {6: [Span]}."""
    out: dict[int, list[Span]] = {}
    for day, text in schedule.items():
        if day not in WEEKDAY_TO_DOW:
            raise ValueError(f"unknown weekday {day!r}")
        spans = parse_hours(text)
        if spans:
            out[WEEKDAY_TO_DOW[day]] = spans
    return out
