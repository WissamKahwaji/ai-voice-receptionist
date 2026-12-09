"""A Clinic API transport that calls the SQL functions directly. TESTS AND SIMULATIONS ONLY.

Production goes over HTTPS (agent.clinic_api.SupabaseTransport) and never
holds a database password. In tests, calling the same functions over a direct
connection lets the agent run end to end against the throwaway test database:
a test can assert that the booking row really exists, not just that the agent
said so ("never confirm a write the API didn't confirm", design doc §15).
Simulations use it too (agent.main), so simulated callers never book into the
real clinic's data.

PostgREST turns JSON strings into the right Postgres types using the function
signature; here we do that conversion ourselves for the few typed parameters.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

DATE_PARAMS = {"p_date_from", "p_date_to", "p_date_of_birth"}
UUID_PARAMS = {"p_call_id", "p_appointment_id"}


def _typed(name: str, value: Any) -> Any:
    if isinstance(value, dict):
        return Jsonb(value)
    if isinstance(value, float):
        return Decimal(str(value))  # numeric parameters; a float has no implicit cast
    if value is None or not isinstance(value, str):
        return value
    if name in DATE_PARAMS:
        return date.fromisoformat(value)
    if name in UUID_PARAMS:
        return uuid.UUID(value)
    return value


class SqlTransport:
    def __init__(self, db_url: str) -> None:
        self._db_url = db_url
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, fn: str, params: dict[str, Any], *, retry: bool) -> Any:
        self.calls.append((fn, params))
        query = sql.SQL("select public.{fn}({args})").format(
            fn=sql.Identifier(fn),
            args=sql.SQL(", ").join(
                sql.SQL("{} => {}").format(sql.Identifier(k), sql.Placeholder(k)) for k in params
            ),
        )
        async with await psycopg.AsyncConnection.connect(self._db_url, autocommit=True) as conn:
            cur = await conn.execute(query, {k: _typed(k, v) for k, v in params.items()})
            row = await cur.fetchone()
        if row is None:
            raise RuntimeError(f"{fn} returned no row")
        return row[0]

    async def aclose(self) -> None:
        """Nothing to close: each call opens and closes its own connection."""
