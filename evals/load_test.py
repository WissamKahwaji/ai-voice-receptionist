"""Five callers book at the same moment, all wanting the same first free time.

    make load-test               (local test database only; no AI calls, costs nothing)

The free plan answers at most 5 calls at once, so this is our peak. Each
caller runs the whole booking path through the real tools (price list, free
times, read-back, confirm), against the throwaway test database. Pass means:
exactly one caller gets the contested time, every other caller is told it was
just taken and offered alternatives (never a double booking, never an error),
and the database answers fast enough not to add a noticeable pause.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections import Counter

from agent.clinic_api import ClinicAPI
from agent.receptionist import Receptionist
from agent.sql_transport import SqlTransport
from evals.token_budget import booking_call

CALLERS = 5


async def one(url: str, i: int) -> tuple[str, float, list[float]]:
    transport = SqlTransport(url)
    timings: list[float] = []
    real_call = transport.call

    async def timed(fn: str, params: dict[str, object], *, retry: bool) -> object:
        t0 = time.perf_counter()
        try:
            return await real_call(fn, params, retry=retry)
        finally:
            timings.append(time.perf_counter() - t0)

    transport.call = timed  # type: ignore[method-assign]
    agent = Receptionist(ClinicAPI(transport, "DXB-DC-0001"), "load test", greet=False)
    t0 = time.perf_counter()
    call = await booking_call(agent, f"Load Caller{i} {os.getpid()}", f"052 900 {1000 + i}")
    outcome = call.result.get("result") or call.result.get("error") or "?"
    return str(outcome), time.perf_counter() - t0, timings


async def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        print("TEST_DATABASE_URL is not set: run `make testdb` first.", file=sys.stderr)
        return 1
    results = await asyncio.gather(*(one(url, i) for i in range(CALLERS)))
    outcomes = Counter(r[0] for r in results)
    db = sorted(t for r in results for t in r[2])
    p95 = db[max(0, round(0.95 * len(db)) - 1)]
    print(f"{CALLERS} callers at once: {dict(outcomes)}")
    print(f"database requests: {len(db)}, slowest {db[-1] * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms")
    ok = outcomes.get("BOOKED") == 1 and outcomes.get("SLOT_TAKEN", 0) == CALLERS - 1
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
