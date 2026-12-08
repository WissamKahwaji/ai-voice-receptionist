"""Fixtures for database tests: the Clinic API's SQL functions, against real Postgres.

These run against a THROWAWAY database (CI's service container, or the local
Docker one that `make test-db` creates), never your Supabase project:
the concurrency test commits real rows. So the URL comes from its own variable,
TEST_DATABASE_URL, and never falls back to SUPABASE_DB_URL. A test suite that
can accidentally write to the real database eventually will.

The database must already be migrated and seeded (CI's `database` job and
`make test-db` both do that first).

Isolation: each test gets a connection inside a transaction that is rolled back
at the end, so tests can't see each other's bookings and leave nothing behind.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest


@pytest.fixture(scope="session")
def db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set (run `make test-db`)")
    return url


@pytest.fixture
def conn(db_url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(db_url) as c:
        yield c
        c.rollback()
