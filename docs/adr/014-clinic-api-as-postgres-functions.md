# ADR-014: Clinic API as Postgres functions, called over Supabase's Data API

- **Status:** Accepted (Phase 1). Wesam can still reverse it; see "Revisit when".
- **Date:** 2026-12-08
- **Refines:** design doc §4.2 ("Supabase Edge Functions + Postgres functions")

## Context

The design separates the agent (the conversation) from the Clinic API (the
business rules), so the LLM can only call a few typed operations and the API
enforces every rule (§4.2). The design left open *where* the API runs:
Edge Functions (TypeScript on Deno), Postgres functions, or both.

Every Phase 1 rule is a rule about data: slot maths over schedules and hours,
no double booking, idempotent retries, identity checks, the cancellation policy.

## Decision

The Clinic API is a set of Postgres functions in `public`
(`supabase/migrations/20261208000000_clinic_api.sql`), called by the agent over
HTTPS at `POST /rest/v1/rpc/<function>` with the server-side secret key.
Helpers live in an `internal` schema the HTTP API does not expose. `EXECUTE` is
revoked from browser roles (`anon`, `authenticated`) and granted only to
`service_role`; the one exception is `keepalive()`, for the scheduled ping.

| | Postgres functions (chosen) | Edge Functions | Agent runs SQL itself |
|---|---|---|---|
| Safety boundary (§4.2) | Kept: only named functions | Kept | **Broken**: agent holds the DB password |
| Booking atomicity | One function = one transaction | Needs care across an HTTP hop | Native |
| Languages and deploys | SQL + Python, one `db push` | + TypeScript, Deno, a second deploy | None extra |
| Latency per tool call | One HTTPS hop | One hop + possible cold start | Lowest |
| Tested in today's CI | Yes (the CI Postgres) | Needs Deno in CI | Yes |

## Consequences

- ➕ No "checked, then someone else booked" gap: the check and the write share a
  transaction, and the no-overlap constraint is the final word (ADR-008).
- ➕ The rules sit next to the data, so a future web booking page or WhatsApp bot
  reuses them unchanged.
- ➕ The database tests exercise the exact code production runs, including a
  20-caller race. That race found a real deadlock in the first version
  (two inserts each waiting on the other's constraint check); bookings are now
  queued per dentist with a transaction-scoped advisory lock.
- ➖ Business logic in PL/pgSQL is less familiar than TypeScript, and harder to
  step through in a debugger. Mitigation: small functions, comments on every
  rule, and tests per rule.
- ➖ PostgREST exposes every function in `public` to any role with `EXECUTE`.
  Forgetting a grant is a security bug, so a test asserts the browser role is
  refused.

## Revisit when

A rule needs something SQL is bad at: calling another service (SMS, WhatsApp,
a real practice-management system), long-running work, or secrets other than
the database's. That code goes in an Edge Function, which calls these same SQL
functions for anything touching bookings.
