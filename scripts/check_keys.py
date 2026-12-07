"""Check that every cloud account in .env works, without spending credits.

    uv run python scripts/check_keys.py

Each check makes one cheap, read-only call (list models / list rooms / list
projects). Nothing is generated, so no Deepgram credit or Groq quota is used.
Secrets are never printed.

Why a script instead of "try it and see": when the agent fails at minute 2 of
a demo call, you want to know in 5 seconds whether it's your code or an
expired key. A senior keeps a one-command health check for every dependency.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

# Allow `python scripts/check_keys.py` from the repo root without installing.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import Settings, get_settings

TIMEOUT = httpx.Timeout(10.0)


@dataclass
class Result:
    name: str
    ok: bool
    detail: str
    ms: int = 0


class Skip(Exception):
    """Raised when the keys for a service are not set yet."""


def _secret(settings: Settings, name: str) -> str:
    value = getattr(settings, name)
    if value is None:
        raise Skip(f"{name.upper()} not set")
    return str(value.get_secret_value())


def _explain(resp: httpx.Response) -> str:
    if resp.status_code in (401, 403):
        return f"HTTP {resp.status_code}: key rejected (typo, revoked, or wrong project?)"
    return f"HTTP {resp.status_code}: {' '.join(resp.text.split())[:150]}"


# --------------------------------------------------------------------------- checks


async def check_livekit(s: Settings, client: httpx.AsyncClient) -> str:
    from livekit import api

    if not s.livekit_url:
        raise Skip("LIVEKIT_URL not set")
    lk = api.LiveKitAPI(
        s.livekit_url, _secret(s, "livekit_api_key"), _secret(s, "livekit_api_secret")
    )
    try:
        rooms = await lk.room.list_rooms(api.ListRoomsRequest())
    finally:
        await lk.aclose()
    return f"connected to {s.livekit_url} ({len(rooms.rooms)} active rooms)"


async def check_deepgram(s: Settings, client: httpx.AsyncClient) -> str:
    key = _secret(s, "deepgram_api_key")
    resp = await client.get(
        "https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {key}"}
    )
    if resp.status_code != 200:
        raise RuntimeError(_explain(resp))
    projects = resp.json().get("projects", [])
    return f"{len(projects)} project(s) visible"


async def check_groq(s: Settings, client: httpx.AsyncClient) -> str:
    key = _secret(s, "groq_api_key")
    resp = await client.get(
        "https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"}
    )
    if resp.status_code != 200:
        raise RuntimeError(_explain(resp))
    models = {m["id"] for m in resp.json().get("data", [])}
    if s.groq_model not in models:
        raise RuntimeError(
            f"key works, but GROQ_MODEL={s.groq_model!r} is not available. "
            f"Some options: {', '.join(sorted(models)[:8])}"
        )
    return f"key works; model {s.groq_model} available"


async def check_gemini(s: Settings, client: httpx.AsyncClient) -> str:
    key = _secret(s, "google_api_key")
    resp = await client.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers={"x-goog-api-key": key},  # header, not ?key=, so it never lands in URL logs
        params={"pageSize": 1000},
    )
    if resp.status_code != 200:
        raise RuntimeError(_explain(resp))
    models = {m["name"].removeprefix("models/") for m in resp.json().get("models", [])}
    if s.gemini_model not in models:
        flash = sorted(m for m in models if "flash" in m)
        raise RuntimeError(
            f"key works, but GEMINI_MODEL={s.gemini_model!r} is not listed. "
            f"Flash models you can use: {', '.join(flash[:8])}"
        )
    return f"key works; model {s.gemini_model} available"


async def check_supabase_api(s: Settings, client: httpx.AsyncClient) -> str:
    if s.supabase_url is None:
        raise Skip("SUPABASE_URL not set")
    key = _secret(s, "supabase_secret_key")
    # New-style keys (sb_secret_...) go in the `apikey` header, not as a Bearer JWT.
    resp = await client.get(
        f"{str(s.supabase_url).rstrip('/')}/rest/v1/clinics",
        headers={"apikey": key},
        params={"select": "id", "limit": "1"},
    )
    if resp.status_code == 200:
        return "REST API reachable; clinics table exists"
    if resp.status_code == 404:
        return "REST API reachable (clinics table not created yet: run the migration)"
    raise RuntimeError(_explain(resp))


async def check_supabase_db(s: Settings, client: httpx.AsyncClient) -> str:
    import psycopg

    url = _secret(s, "supabase_db_url")
    async with await psycopg.AsyncConnection.connect(url, connect_timeout=10) as conn:
        cur = await conn.execute("select current_setting('server_version')")
        row = await cur.fetchone()
    return f"connected; Postgres {row[0] if row else '?'}"


async def check_langfuse(s: Settings, client: httpx.AsyncClient) -> str:
    public, secret = _secret(s, "langfuse_public_key"), _secret(s, "langfuse_secret_key")
    base = str(s.langfuse_base_url).rstrip("/")
    resp = await client.get(f"{base}/api/public/projects", auth=(public, secret))
    if resp.status_code != 200:
        raise RuntimeError(_explain(resp) + f" (is LANGFUSE_BASE_URL={base} your region?)")
    names = [p.get("name", "?") for p in resp.json().get("data", [])]
    return f"project: {', '.join(names) or '?'}"


CHECKS: dict[str, Callable[[Settings, httpx.AsyncClient], Awaitable[str]]] = {
    "LiveKit Cloud": check_livekit,
    "Deepgram": check_deepgram,
    "Groq": check_groq,
    "Gemini": check_gemini,
    "Supabase API": check_supabase_api,
    "Supabase DB": check_supabase_db,
    "Langfuse": check_langfuse,
}


async def run_one(
    name: str,
    fn: Callable[[Settings, httpx.AsyncClient], Awaitable[str]],
    s: Settings,
    client: httpx.AsyncClient,
) -> Result | None:
    start = time.perf_counter()
    try:
        detail = await asyncio.wait_for(fn(s, client), timeout=15)
        ok = True
    except Skip as exc:
        return Result(name, False, f"skipped: {exc}")
    except Exception as exc:  # we want *any* failure reported, not a crash
        detail, ok = (str(exc) or type(exc).__name__), False
    return Result(name, ok, detail, int((time.perf_counter() - start) * 1000))


async def main() -> int:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        # Run all checks concurrently: total time = slowest check, not the sum.
        results = await asyncio.gather(
            *(run_one(n, fn, settings, client) for n, fn in CHECKS.items())
        )
    width = max(len(n) for n in CHECKS)
    failures = 0
    for r in results:
        if r is None:
            continue
        if r.ok:
            mark = "OK  "
        elif r.detail.startswith("skipped"):
            mark = "SKIP"
            failures += 1
        else:
            mark = "FAIL"
            failures += 1
        timing = f" ({r.ms} ms)" if r.ms else ""
        print(f"[{mark}] {r.name:<{width}}  {r.detail}{timing}")
    print()
    if failures:
        print(f"{failures} service(s) not ready. See docs/SETUP.md for where each key lives.")
        return 1
    print("All services reachable. Phase 0 accounts are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
