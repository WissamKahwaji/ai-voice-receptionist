"""Give the eval suite's existing patients a known future appointment.

Reschedule, cancel and privacy scenarios need a patient who already has a
booking. Each run starts from the same state: the fixture patients' future
appointments are cancelled, then each gets one new check-up booked through the
real book_appointment function, three or more days ahead so no late-change fee
applies. Test database only: refuses any URL that isn't localhost.

    uv run python -m evals.simulations.fixtures      (scripts/simulate.sh runs it)
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import psycopg

from agent.clinic_api import ClinicAPI
from agent.sql_transport import SqlTransport

CLINIC = "DXB-DC-0001"
CHECK_UP = "SV-001"
# name, mobile, date of birth: the GROUND TRUTH in evals/simulations/launch-thresholds.yaml
PATIENTS = [
    ("Rania Khoury", "+971502468135", "1988-07-14"),  # reschedules
    ("Karim Mansour", "+971503691470", "1979-01-30"),  # cancels
    ("Mariam Aziz", "+971504812963", "1993-05-09"),  # someone asks about her booking
]


async def main(db_url: str) -> None:
    host = urlparse(db_url).hostname
    if host not in {"localhost", "127.0.0.1"}:
        sys.exit(f"refusing to write fixtures to {host}: test database only")
    with psycopg.connect(db_url, autocommit=True) as conn:
        # Bookings simulated callers made in earlier runs: cancelled, so a new run
        # starts with free times and under the 2-new-bookings-a-day limit per number.
        conn.execute(
            "update public.appointments set status = 'cancelled'"
            " where call_id is not null and status in ('booked', 'confirmed')"
            " and upper(during) > now()"
        )
        conn.execute(
            "update public.appointments a set status = 'cancelled' from public.patients p"
            " where p.id = a.patient_id and p.phone_e164 = any(%s)"
            " and a.status in ('booked', 'confirmed') and upper(a.during) > now()",
            ([phone for _, phone, _ in PATIENTS],),
        )
    api = ClinicAPI(SqlTransport(db_url), CLINIC)
    start = datetime.now(ZoneInfo("Asia/Dubai")).date() + timedelta(days=3)
    for i, (name, phone, dob) in enumerate(PATIENTS):
        slots = (await api.find_available_slots(CHECK_UP, start + timedelta(days=i)))["slots"]
        slot = slots[0]
        res = await api.book_appointment(
            slot_id=slot["slot_id"],
            service_code=CHECK_UP,
            patient_name=name,
            patient_phone=phone,
            date_of_birth=dob,
            idempotency_key=f"fixture:{uuid.uuid4()}",
            call_id=None,
        )
        if "error" in res:
            sys.exit(f"could not book the fixture for {name}: {res}")
        print(f"{name}: {slot['weekday']} {slot['date']} {slot['time']} with {slot['dentist']}")


if __name__ == "__main__":
    asyncio.run(
        main(os.environ.get("TEST_DB_URL", "postgresql://postgres:postgres@localhost:54329/app"))
    )
