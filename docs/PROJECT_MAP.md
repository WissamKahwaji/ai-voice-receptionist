# Project map

A guided tour of the repository: what each folder and file is for, how the
pieces connect, and where to look when you need to change something.

- **What and why:** [system-design.md](system-design.md)
- **Decisions:** [adr/](adr/)
- **This file:** *where* things live. Update it in the same commit when you add,
  move or remove a top-level folder or an important file.

Last updated: end of Phase 0 (commit `e22621b`).

---

## 1. The big picture

```
 data/ ──► ingest/ ──► Supabase Postgres ◄── agent/tools/ ◄── agent/main.py ◄── LiveKit (caller)
 (facts)   (validate   (schema from          (Phase 1)        (one process
            + load)     supabase/migrations/)                  per call)

 tests/ · Makefile · pre-commit · .github/workflows/  ──►  keep every arrow above correct
```

Two rules shape the layout:

1. **The agent decides what to *say*; the database decides what is *allowed*.**
   The LLM never writes SQL or touches tables directly. It can only call a small
   set of typed tools, and the database enforces the rules (no double booking,
   identity checks, clinic scoping). See design doc §4.2.
2. **Everything that changes behaviour is a file in git**: schema (migrations),
   prompts (versioned files), settings (`config.py`), checks (CI). Nothing is
   configured by clicking in a dashboard.

---

## 2. Where to start reading

| Order | File | Why |
|---|---|---|
| 1 | [README.md](../README.md) | One-page overview and quick start |
| 2 | [agent/config.py](../agent/config.py) | Every setting the app reads |
| 3 | [agent/main.py](../agent/main.py) | Where a call starts |
| 4 | [supabase/migrations/…initial_schema.sql](../supabase/migrations/20261207000000_initial_schema.sql) | The data model |
| 5 | [ingest/validation.py](../ingest/validation.py) → [ingest/seed.py](../ingest/seed.py) | How data gets in, and what is rejected |
| 6 | [tests/](../tests/) | What is guaranteed, in executable form |
| 7 | [Makefile](../Makefile) → [.github/workflows/ci.yml](../.github/workflows/ci.yml) | How it is checked |

---

## 3. Folder by folder

Status legend: **Live** = in use now · **Stub** = shape only · **Planned** = arrives in the phase shown.

### `agent/`: the receptionist (the product)

| Path | Status | Responsibility |
|---|---|---|
| `main.py` | Stub | Worker entry point. LiveKit calls `entrypoint()` once per call, in its own process, so one crashed call can't affect others. The voice pipeline (VAD, STT, LLM, TTS) is wired in Phase 2. |
| `config.py` | Live | The only place that reads environment variables. Typed with pydantic-settings; secrets are `SecretStr` (masked in logs); blank values mean "not set". `Settings.missing()` lists keys a feature still needs. |
| `prompts/` | Planned (Phase 1) | Versioned system prompts as plain files (`receptionist.v1.md`). A prompt change is a behaviour change: it gets its own diff, review and version number on every trace. |
| `tools/` | Planned (Phase 1) | The functions the LLM may call (clinic info, slots, booking, verification). Thin, typed, validated on the server side. |

### `supabase/`: the database (system of record)

| Path | Status | Responsibility |
|---|---|---|
| `migrations/20261207000000_initial_schema.sql` | Live | The whole schema: 18 tables (see below), constraints, and Row Level Security enabled on every table (deny by default). |
| `migrations/20261207010000_api_grants.sql` | Live | Explicit Data API permissions: only `service_role` (server-side secret key) gets table access. |
| `config.jsonc`, `.gitignore` | Live | Supabase CLI settings. |

Tables by area:

| Area | Tables |
|---|---|
| Clinic facts | `clinics`, `clinic_hours`, `services`, `clinic_services`, `insurers`, `clinic_insurers` |
| Dentists | `dentists`, `dentist_schedules`, `clinic_service_providers` |
| Bookings | `patients`, `appointments` |
| Call records | `calls`, `call_events`, `tool_invocations`, `handoffs` |
| Knowledge base (RAG) | `kb_documents`, `kb_chunks` |
| Analytics | `clinic_metrics_monthly` |

**Rule:** schema changes are new migration files, applied with `supabase db push`.
Never edit an applied migration and never change tables in the dashboard.

### `ingest/`: offline data jobs

| Path | Status | Responsibility |
|---|---|---|
| `validation.py` | Live | Pure functions (no I/O) that check every row. **REJECT**: a fact the agent would say wrongly on a call; not loaded. **FLAG**: suspicious analytics; loaded and reported. |
| `seed.py` | Live | Validate, then load in one transaction (all or nothing). Upserts keyed on stable IDs, so re-running is safe. `--dry-run` needs no database. |

### `data/`: synthetic dataset (read-only for this repo's tools)

| Path | Responsibility |
|---|---|
| `raw/dubai_dental_clinics.csv` | 300 clinics: operational facts + monthly analytics |
| `knowledge_base/structured/*.json` | The flagship clinic: services and prices, doctors, insurance, policies, FAQs, 4 sample calls |
| `knowledge_base/documents/*.md`, `kb_chunks.jsonl` | Long-form text for RAG (embedded in Phase 3) |
| `scripts/` | The generators that produced the dataset |
| `README.md` | Dataset documentation |

### `tests/`: automated guarantees (`make test`)

| File | What it pins down |
|---|---|
| `test_validation.py` | One test per data rule, run against the real dataset |
| `test_config.py` | `.env.example` and `config.py` agree; secrets never print; blank values count as unset |
| `test_smoke.py` | Every module imports; the worker exposes an entry point |

### `evals/`: Planned (Phase 4)

Scenario evals with simulated callers and judge rubrics. Seeded from
`data/knowledge_base/structured/sample_conversations.json`.

### `scripts/`

| File | Responsibility |
|---|---|
| `check_keys.py` | `make keys`: one cheap, read-only call per cloud service; never prints secrets |

### `docs/`

| Path | Responsibility |
|---|---|
| `system-design.md` | The approved architecture: requirements, latency budget, tools, data model, phases |
| `adr/` | One Architecture Decision Record per significant choice (001–013). Read the ADR before changing that decision; write a new one to reverse it. |
| `SETUP.md` | Phase 0 setup guide: tools, accounts, keys, database |
| `PROJECT_MAP.md` | This file |

---

## 4. Root files: tooling and configuration

| File | Responsibility |
|---|---|
| `Makefile` | Short names for daily commands (`make help`). `make check` = everything CI runs except the database and Docker jobs. |
| `pyproject.toml` | Dependencies, plus ruff, mypy (`--strict`) and pytest settings |
| `uv.lock` | Exact versions of every package; identical on your Mac, CI and the cloud. Never edit by hand. |
| `.python-version` | Python 3.13 (read by uv) |
| `.env.example` | Committed template documenting every setting, with no values |
| `.env` | Your real keys. Git-ignored; never leaves your machine. |
| `Dockerfile`, `.dockerignore` | The agent image LiveKit Cloud runs (deployed in Phase 2) |
| `.pre-commit-config.yaml` | Runs on every commit: format, lint, types, YAML/TOML checks, **gitleaks** (secret scanner) |
| `.github/workflows/ci.yml` | On every push: ① lint + types + tests ② migrate and seed a throwaway Postgres (twice, to prove idempotency) ③ build the Docker image |
| `.github/workflows/keepalive.yml` | Pings Supabase every 3 days so the free project isn't paused |
| `.vscode/` | Editor settings (Ruff format-on-save, `.venv` interpreter) for Antigravity/VS Code |
| `.gitignore` | Keeps `.env`, `.venv`, caches and OS files out of git |

---

## 5. "I want to change X, where do I go?"

| I want to… | Go to | Then run |
|---|---|---|
| Add or change a setting | `agent/config.py` **and** `.env.example` | `make test` (a test checks they agree) |
| Change the database | New file in `supabase/migrations/` | `make check`, `supabase db push` |
| Fix or add a data rule | `ingest/validation.py` + a test in `tests/test_validation.py` | `make check` |
| Reload the data | nothing to edit | `make seed` (safe to repeat) |
| Change what the agent says | `agent/prompts/` (new version file) | tests + evals |
| Give the agent a new ability | `agent/tools/` | tests |
| Check every cloud key | nothing to edit | `make keys` |
| Add a Python package | nothing to edit by hand | `uv add <package>` (updates `pyproject.toml` + `uv.lock`) |
| Change a CI check | `.github/workflows/ci.yml` | push; watch the Actions tab |
| Record or reverse a decision | Copy `docs/adr/000-template.md` to the next number | review |
