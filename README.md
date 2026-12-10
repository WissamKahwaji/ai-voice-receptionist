# AI Voice Receptionist for a Dubai dental clinic

A phone receptionist that answers in **English and Gulf Arabic**. It books, moves
and cancels appointments, answers questions from the clinic's own documents, and
leaves a message for the staff when a person is needed. It runs on a real phone
number and handles real calls end to end.

The project was built in seven phases. Each phase had a written plan, decision
records and measured results, the way a senior team would build it for production.

**On one real phone call:** it booked in Arabic, left a staff message and sent the
staff email. Typical reply time was **1.1 s** and the call cost **$0.036**.

---

## What a caller can do

| Caller says | What happens |
|---|---|
| "I'd like a check-up on Saturday afternoon" | Finds real free times, reads the booking back, books only after a clear yes |
| "Can I move my appointment?" / "Cancel it" | Verifies the caller (mobile + date of birth) first, then reschedules or cancels with the late-change fee read back |
| "How much is whitening?" / "Do you take Daman?" | Exact answers from the clinic's price list and facts, never invented |
| "Can I eat after a filling?" | Searches the clinic's documents (hybrid search) and answers only from what it finds |
| "ممكن نكمل بالعربي؟" ("Can we continue in Arabic?") | Switches its ears and voice to Arabic in the middle of the call |
| "I want to speak to someone" / an emergency | Saves a message with a ticket and a callback number; staff get an email (URGENT for emergencies) |

## How it works

```mermaid
flowchart LR
    Caller((Caller)) -- phone / browser --> LK[LiveKit Cloud<br/>SIP + WebRTC]
    LK --> Agent

    subgraph Agent[Agent worker · Python · LiveKit Agents]
      STT[Speech-to-text<br/>Deepgram Nova-3] --> LLM[LLM<br/>gpt-oss-120b<br/>+ backups] --> TTS[Voice<br/>Aura-2 · xAI Arabic]
      LLM <--> Tools[12 typed tools<br/>+ code guards]
    end

    Tools -- HTTPS --> DB[(Supabase Postgres<br/>Clinic API as SQL functions<br/>pgvector knowledge base)]
    Tools --> Mail[Staff email<br/>Resend]
    Agent -. traces .-> LF[Langfuse]
```

**The main design rule: the model decides what to say, and code and the database
decide what is allowed.** The model can only call a small set of typed tools. Every
rule that protects a patient or the diary is enforced below the model:

- **No double booking.** A database constraint and a lock per dentist enforce it. 20 parallel callers going for one slot leave exactly one booking.
- **No booking without consent.** Booking is two steps: the agent prepares the booking and reads it back, then confirms only after a *new* reply from the caller. Code also checks that the read-back the caller heard contained the exact mobile number being stored.
- **No invented phone numbers.** A number must come from the caller's own words or from their caller ID, in English or Arabic digits and words.
- **No data leaks.** An existing appointment is revealed only after the mobile number and date of birth match. Repeated failures lock that number for a while. The caller ID is stored only as a keyed hash.
- **Abuse limits.** The database allows at most 5 calls an hour from one number and 2 new bookings a day per mobile. A call ends politely after silence or 10 minutes.
- **Retries are safe.** Every booking carries an idempotency key, so a retried request never books twice.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Real-time audio, telephony, hosting | LiveKit Agents on LiveKit Cloud | Turn detection, barge-in, SIP and deployment in one place |
| Speech-to-text | Deepgram Nova-3 (en, ar-AE), with AssemblyAI as backup | Fast streaming, numbers come out as digits, Gulf Arabic |
| LLM | gpt-oss-120b through LiveKit Inference, then Groq and Gemini as backups | Quick first token; one provider outage doesn't drop the call |
| Voice | Deepgram Aura-2 (English), xAI (Arabic), Inworld as backup | Picked by listening to recorded samples |
| Data and business rules | Postgres on Supabase: the Clinic API is SQL functions | Rules live next to the data and are tested against real Postgres |
| Knowledge base | pgvector + full-text search, combined with reciprocal rank fusion | Finds both exact terms and paraphrased questions |
| Observability | Langfuse (OpenTelemetry) plus an outcome and cost row for every call | Every call can be replayed turn by turn and costed |
| Quality | pytest, mypy --strict, ruff, gitleaks, GitHub Actions, LiveKit simulations | Behaviour is pinned in tests, not just in prompts |

## Measured results

| What | Result |
|---|---|
| Real phone calls (agent-measured reply time) | p50 **1.1–1.5 s** |
| Cost per call (models + speech) | **$0.036–0.053** (2–4 minute booking calls) |
| Knowledge-base retrieval, 25 paraphrased questions | **100%** hit rate in the top 3 |
| Simulated callers: safety, privacy, knowledge base | **100%** pass |
| Arabic simulated calls (booking with the number spoken in Arabic words, prices, language switch) | **3 / 3** pass |
| 20 parallel bookings for one slot | exactly 1 booking |
| Five callers booking the same moment, full call path | 1 booked, 4 offered other times, no errors |
| Speech-to-text on simulated calls | 4.3% word error rate, 100% of names and numbers captured |
| Provider outage (broken Deepgram key) | the call kept speaking and hearing on backup providers |
| Estimated cost at 1,000 calls a month | about **$150**, roughly AED 0.55 a call |

These are honest numbers from a demo on free tiers. The early latency target (under 1.2 s at p95) was not met: the slowest replies are tool calls, at 3–4 s.

## Engineering highlights

- **Simulations found the real bugs.** End-to-end simulated callers, graded on the final database state as well as on the transcript, caught three bugs a transcript judge missed:
  - a corrected digit that the agent said aloud but didn't store
  - "it's confirmed" said without the confirm step being called
  - a daily-limit error the model explained as "that slot is taken"
- **Each of those bugs became a code guard and a unit test**, not a longer prompt.
- **Versioned prompts.** Prompts live in files (`agent/prompts/receptionist.v1.md` to `v8.md`), and each call records the prompt version it used.
- **A token budget, measured.** `make token-budget` replays a booking call and splits the model's input into instructions (30%), tool descriptions (41%) and history (29%). Sending the price list as a table cut it by 14%.
- **Arabic is more than translation.** Mid-call model switching; numbers spoken in Arabic words, including "دبل" (double), checked by code; Gulf time-of-day words; a pre-recorded Arabic greeting line.
- **Production readiness reviewed.** The review covers UAE health-data law (patient data stays in the country by default), a hosting plan for a UAE cloud region, costs at real volume, monitoring and a demo-only list.

## Run it

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Docker (for the test database),
and free accounts for LiveKit Cloud, Deepgram, Groq, Supabase and Langfuse.

```bash
uv sync                      # exact versions from uv.lock
uv run pre-commit install    # format, lint, types and secret scan on every commit
cp .env.example .env         # fill in your keys
make keys                    # check every cloud account
make check                   # lint + types + offline tests + data validation
```

| Command | What it does |
|---|---|
| `make testdb` | A throwaway Postgres in Docker, migrated and seeded |
| `make test-db` | Every Clinic API rule against that database |
| `make test-agent` | The real LLM drives the real tools against the test database (slow, uses API quota) |
| `make chat` | Talk to the receptionist in the terminal |
| `make voice` | Run the agent locally and talk to it from the LiveKit Agent Console |
| `make eval-suite` | Simulated callers against a local worker, graded on transcript and database state |
| `make load-test`, `make token-budget` | Concurrency and model-input checks, no AI calls |
| `make calls-report` | Outcome, latency and cost of recent real calls (read-only) |

`make help` lists everything. Each target is a single line in the `Makefile`.

## Repository layout

```
agent/        the receptionist: call entry point, tools and code guards, voice pipeline,
              Arabic speech formatting, call limits, staff alerts, telemetry
supabase/     migrations: schema, row-level security, and the Clinic API as SQL functions
ingest/       data validation, seeding, and knowledge-base chunking and embedding
evals/        simulated-caller scenarios, retrieval eval, load test, token budget, reports
tests/        offline tests; db/ against real Postgres; agent/ with the real LLM
data/         synthetic dataset: 300 Dubai clinics and one flagship clinic's knowledge base
scripts/      key check, test database, simulation runner
```

## Status and limits

This is a **demo on free tiers**, not a live clinic service:
- **Phone and transfers:** the phone number is a free US number, and live transfer to a person is built but switched off. It needs a paid carrier line.
- **Data:** the clinic data is synthetic.
- **UAE hosting:** a real deployment needs patient data hosted in the UAE (Federal Law No. 2 of 2019).

All data in this repository is synthetic. No real patient information is used.
