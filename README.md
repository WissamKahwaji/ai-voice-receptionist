# AI Voice Receptionist (Dubai dental clinic)

A voice agent that answers a dental clinic's phone: books, reschedules and cancels
appointments, answers questions from the clinic's own data, and hands off to a
human when it should. Built as a learning project, the way a senior team would
build it for production.

- **Design:** [docs/system-design.md](docs/system-design.md) (what and why)
- **Decisions:** [docs/adr/](docs/adr/) (one file per decision)
- **First-time setup:** [docs/SETUP.md](docs/SETUP.md) (tools, accounts, keys)
- **Data:** [data/README.md](data/README.md) (synthetic, safe to share)

- **Project map:** [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md) (what each folder and file is for)

> Status: **Phase 1, the receptionist works in text** (Clinic API, prompt, tools,
> tests). Talk to it with `make chat`. Next: **Phase 2, voice over WebRTC.**

## Quick start

```bash
uv sync                      # create .venv with the exact versions in uv.lock
uv run pre-commit install    # run the checks on every commit
cp .env.example .env         # then fill it in (docs/SETUP.md)
make keys                    # verify every cloud account works
make check                   # lint + types + tests + data validation
```

Run `make help` for every command. Each one is a single line in the `Makefile`,
so you can always see the real command underneath.

## Layout

```
agent/                 LiveKit Agents worker: the *conversation*
  main.py              LiveKit entrypoint (text now; voice pipeline in Phase 2)
  chat.py              `make chat`: talk to the receptionist in the terminal
  receptionist.py      the agent: per-call state + the tools the LLM may call
  clinic_api.py        typed HTTPS client for the Clinic API (retry/timeout policy)
  llm.py               Groq, with Gemini as automatic fallback (ADR-004)
  config.py            every setting, typed and validated (pydantic-settings)
  prompts/             versioned system prompts (receptionist.v1.md)
ingest/                offline data jobs
  validation.py        rules that reject bad operational data and flag bad analytics
  seed.py              validate + load data/ into Postgres (idempotent)
supabase/              database: the *business rules* (Supabase CLI layout, ADR-013)
  migrations/          schema + the Clinic API as SQL functions (ADR-014)
scripts/check_keys.py  one-command health check for every cloud account
tests/                 fast offline tests; db/ (SQL API) and agent/ (real LLM) opt-in
evals/                 scenario evals (Phase 4)
docs/                  design doc, ADRs, setup guide
data/                  synthetic dataset + clinic knowledge base (untouched by this repo's tools)
```

**Why the agent and the database are separate:** the agent decides *what to say*;
the database and Clinic API decide *what is allowed*. The LLM can never write to
a table directly, so one bad generation can't double-book a slot or leak another
patient's data (design doc, section 4.2).

## The quality gates, and why each exists

| Gate | Tool | Catches |
|---|---|---|
| Format | `ruff format` | Style debates. Diffs show logic, not whitespace. |
| Lint | `ruff check` | Likely bugs, unsafe patterns, naive datetimes (fatal in a booking app). |
| Types | `mypy --strict` | Wrong arguments and `None` handling before runtime. |
| Tests | `pytest` | Broken behaviour. Data rules are pinned against the real dataset. |
| Secrets | `gitleaks` (pre-commit) | API keys about to be committed. |
| Schema | CI `database` job | A migration that doesn't apply, or a seed that isn't idempotent. |
| Image | CI `docker` job | A Docker build that would fail at deploy time. |

Pre-commit runs the fast gates on your machine in seconds; CI runs all of them
on every push, so `main` is always green.

## Configuration

All settings live in `agent/config.py` and are documented in `.env.example`.
A test fails if the two disagree. `.env` holds your real keys and is in
`.gitignore`; it never leaves your Mac. In the cloud, the same variables are
set as LiveKit Cloud secrets (Phase 2).
