"""Recent real calls, phone next to browser: how they ended, how fast, what they cost.

    make calls-report            (reads SUPABASE_DB_URL; read-only)

Phone (pstn) and browser (webrtc) calls are compared on the same numbers the
agent stores at the end of every call (agent/main.py: _record_call_end).
LiveKit can't simulate a phone caller without an outbound line, so real calls
are the phone-path measurement on the free setup.
"""

from __future__ import annotations

import os
import sys

import psycopg
from dotenv import load_dotenv

QUERY = """
select c.channel, c.started_at at time zone 'Asia/Dubai', c.outcome, c.turns,
       (c.usage ->> 'e2e_p50_ms')::int, (c.usage ->> 'e2e_p95_ms')::int, c.cost_usd
  from public.calls c
 where c.ended_at is not null
 order by c.started_at desc
 limit %s
"""


def main(limit: int = 10) -> int:
    load_dotenv(".env")
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        print("SUPABASE_DB_URL is not set")
        return 2
    with psycopg.connect(url) as conn:
        conn.read_only = True
        rows = conn.execute(QUERY, (limit,)).fetchall()
    print(
        f"{'channel':<8} {'started (Dubai)':<17} {'outcome':<12} {'turns':>5} "
        f"{'p50 ms':>7} {'p95 ms':>7} {'cost $':>7}"
    )
    for channel, started, outcome, turns, p50, p95, cost in rows:
        print(
            f"{channel or '-':<8} {started:%Y-%m-%d %H:%M} {outcome or '-':<12} "
            f"{turns or 0:>5} {p50 or '-':>7} {p95 or '-':>7} {float(cost or 0):>7.4f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10))
