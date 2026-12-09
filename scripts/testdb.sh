#!/usr/bin/env bash
# (Re)create a throwaway Postgres for `make test-db` and `make test-agent`:
# a Docker container with pgvector (like Supabase), Supabase's built-in roles,
# every migration in order, then the seed. Safe to run again: it starts clean.
set -euo pipefail
cd "$(dirname "$0")/.."

NAME=voice-agent-testdb
PORT=54329
URL="postgresql://postgres:postgres@localhost:${PORT}/app"

if ! docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" -e POSTGRES_PASSWORD=postgres -p "${PORT}:5432" \
    pgvector/pgvector:pg17 >/dev/null
  until docker exec "$NAME" pg_isready -U postgres -q; do sleep 1; done
  sleep 1
fi

psql_() { docker exec -i "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q "$@"; }

# Roles every Supabase project has built in (same as CI).
psql_ -c "do \$\$ begin
  if not exists (select from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
  if not exists (select from pg_roles where rolname = 'service_role') then create role service_role nologin bypassrls; end if;
end \$\$;"
psql_ -c "drop database if exists app with (force);" -c "create database app;"
for f in supabase/migrations/*.sql; do
  echo "-> $f"
  psql_ -d app < "$f"
done
SUPABASE_DB_URL="$URL" uv run python -m ingest.seed --quiet
# The knowledge base: embeddings come from .cache/ after the first run (no API
# calls). Not fatal: the Clinic API tests don't need it; simulations do.
SUPABASE_DB_URL="$URL" uv run python -m ingest.kb | tail -1 || echo "Knowledge base NOT loaded (see above)."
echo "Test database ready: $URL"
