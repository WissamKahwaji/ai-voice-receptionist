# Phase 1 plan: the brain in text

- **Status:** Built and tested locally (ADR-014). Remaining: apply the migration to Supabase, then add the GitHub secrets the keepalive workflow needs.
- **Goal (design doc §16):** the receptionist works in a text chat, with no audio.
  It answers clinic questions from the database and books, reschedules and
  cancels appointments correctly.
- **Exit criteria:** book, reschedule and cancel all work correctly in text chat
  (checked in the database); unit, database and behaviour tests are green;
  20 parallel bookings for one slot give exactly 1 winner.

---

## 1. The one decision to make first

The design doc (§4.2) puts the **Clinic API** (the business rules) in Supabase
Edge Functions plus Postgres functions. For Phase 1 I recommend **Postgres
functions only**, called over HTTPS through Supabase's Data API (`/rest/v1/rpc/…`).
This would be recorded as **ADR-014**.

| | A. Postgres functions via `/rpc` (recommended) | B. Edge Functions (TypeScript/Deno) + Postgres | C. Agent talks SQL directly (psycopg) |
|---|---|---|---|
| Safety boundary (§4.2) | Kept: agent can only call named functions | Kept | **Broken**: agent holds the DB password |
| Booking atomicity | Native: function = one transaction | Needs care across the HTTP hop | Native |
| Extra languages/deploys | None | TypeScript + Deno + a second deploy | None |
| Latency per tool call | One HTTPS hop | HTTPS hop + function cold start (can be 100s of ms) | Lowest |
| Testable in our CI today | Yes: the CI Postgres already applies migrations | Needs Deno in CI | Yes |

**Why A:** every rule we need (slot maths, no double booking, idempotency,
identity checks, cancellation policy) is a data rule that belongs next to the
data. Postgres enforces it in one transaction, so there is no "checked, then
someone else booked" gap. Edge Functions stay available for later, for things
SQL is bad at (sending SMS, calling webhooks).

**Security for A:** the functions are the API. `EXECUTE` on them is granted to
`service_role` only (browser keys get nothing). Every function takes the
`clinic_id` and filters by it (ADR-012). The agent never receives internal
IDs it doesn't need: callers are identified by an opaque, expiring
`patient_token` from `verify_caller`.

---

## 2. Work breakdown

Each task ends green (`make check`, CI) and is one commit.

| # | Task | Main files | Tests |
|---|---|---|---|
| 1 | **ADR-014** (decision above) + update PROJECT_MAP | `docs/adr/014-…md` | none |
| 2 | **Read API**: `get_clinic_info(topic)`, `list_services(category?)` | `supabase/migrations/…_clinic_api_read.sql` | DB tests: right facts, clinic scoping, unknown topic → error code |
| 3 | **Slots**: `find_available_slots(service, date_from, date_to, dentist?, time_of_day?)`. Builds slots from dentist schedules ∩ clinic hours, minus booked appointments and the past, in the clinic's timezone (Asia/Dubai). Max 5, spread across days. | `…_clinic_api_slots.sql` | DB tests: closed days, lunch gaps, timezone edges, service ↔ dentist match, booked slots removed |
| 4 | **Booking**: `book_appointment(slot, service, patient{name, phone}, idempotency_key)`. Normalises phone to E.164, upserts the patient, inserts inside the no-overlap constraint. Returns `{status:"booked"}`, or `SLOT_TAKEN` with up to 3 alternatives. Same key twice gives the same booking. | `…_clinic_api_booking.sql` | DB tests: happy path, idempotent retry, `SLOT_TAKEN` + alternatives, invalid service/date errors. **Concurrency test: 20 parallel bookings → exactly 1 succeeds** |
| 5 | **Identity + manage**: `verify_caller(phone, dob)` → opaque token (30 min, 3 failed attempts then locked → handoff); `lookup_appointments(token)`; `reschedule_appointment`; `cancel_appointment` (24 h policy from the clinic's policies) | `…_clinic_api_manage.sql` (+ `caller_sessions` table) | DB tests: wrong DOB, lockout, token expiry, someone else's appointment is invisible, late-cancel policy |
| 6 | **Handoff**: `take_message(reason, summary, callback_number)` → ticket id (`handoffs` table) | `…_clinic_api_handoff.sql` | DB test |
| 7 | **Python client**: typed async wrapper over `/rpc` (httpx, 2 s timeout, one retry for reads only, errors mapped to codes the LLM can act on) | `agent/clinic_api.py` | Unit tests with a mocked HTTP transport |
| 8 | **Prompt v1**: the §7.2 structure (persona, voice rules, facts policy, safety, booking procedure, identity, handoff) + dynamic context (now in Asia/Dubai, open/closed, caller number). Under 1,500 tokens. | `agent/prompts/receptionist.v1.md`, `agent/prompts/__init__.py` (loader + version) | Unit test: renders, under the token budget, version exposed |
| 9 | **Agent + tools**: `Receptionist` agent class with LiveKit `@function_tool`s that call the client. Booking idempotency key generated in code, not by the LLM. | `agent/receptionist.py` (tools live on the agent class; no separate tools/ package) | Unit tests for argument validation |
| 10 | **Text chat**: talk to it in the terminal. `make chat` runs LiveKit's console mode in text-only mode (`python -m agent.main console --text`), with Groq as the LLM and no audio. | `agent/main.py`, `Makefile` | Smoke test |
| 11 | **Behaviour tests** (LiveKit's pytest testing API, Groq, LLM-as-judge for fuzzy checks): books with the right tool args after a read-back and a "yes"; never states a price without calling a tool; refuses medical advice; follows the emergency script; won't reveal appointments before verification; handles `SLOT_TAKEN`. Seeded from `sample_conversations.json`. | `tests/agent/…` | Marked `llm`, run with `make test-agent` |
| 12 | **Docs + demo**: README status, PROJECT_MAP, a short "how to demo Phase 1" section; retrospective notes | docs | none |

**Order:** 1 → 2 → 3 → 4 → 5 → 6 (database first, because it is the source of
truth) → 7 → 8 → 9 → 10 → 11 → 12.

---

## 3. Testing strategy

| Layer | Runs where | Notes |
|---|---|---|
| Unit (Python) | `make test`, pre-commit, CI | No network, no DB |
| Database (SQL functions) | CI `database` job (throwaway Postgres) and `make test-db` locally | Each test runs in a transaction that is rolled back. The concurrency test commits, so it runs only against CI's throwaway database, never your Supabase project. |
| Agent behaviour (LLM) | `make test-agent` locally | Uses your Groq key and free quota, so not on every push yet. Adding it to CI (as a GitHub secret, nightly) is a Phase 4 item. |

---

## 4. Risks and how the plan handles them

| Risk | Mitigation |
|---|---|
| Date bugs ("next Tuesday", timezones) | Date injected from the system in Asia/Dubai; the function validates ISO dates; DB tests cover edges |
| Model invents IDs or books without consent | Server-side validation; idempotency key made in code; prompt requires read-back + "yes", and a behaviour test checks it |
| Groq free-tier rate limits during tests | Small, focused behaviour suite; retries with backoff; run on demand |
| Slow seeding from your Mac to Ireland (~20 min) | Not needed for Phase 1 (data already loaded). Batching the loader is a small optional task if you want it. |

---

## 5. Out of scope for Phase 1

Voice (Phase 2), RAG / `search_knowledge_base` (Phase 3), tracing to Langfuse
and scenario evals (Phase 4), phone calls and live transfer (Phase 5), Arabic (Phase 6).
