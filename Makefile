# Short names for the commands you run every day. `make help` lists them.
# Each target is one line, so you can always see (and learn) the real command.
.PHONY: help install check fmt lint typecheck test test-db test-agent chat voice keyterms simulate testdb testdb-stop keys seed-check seed db-push kb-check kb-check-quiet ingest-kb eval-retrieval eval-suite eval-report calls-report token-budget load-test

help:            ## list commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

install:         ## install deps + git hooks
	uv sync
	uv run pre-commit install

fmt:             ## format code
	uv run ruff format .
	uv run ruff check --fix .

lint:            ## lint (no changes)
	uv run ruff format --check .
	uv run ruff check .

typecheck:       ## mypy --strict
	uv run mypy

test:            ## run the fast offline tests
	uv run pytest

# A throwaway Postgres in Docker for the database and agent tests. Never your
# Supabase project: these tests commit real rows (see tests/db/conftest.py).
TEST_DB_URL ?= postgresql://postgres:postgres@localhost:54329/app

testdb:          ## (re)create the local test database: migrations + seed
	./scripts/testdb.sh

testdb-stop:     ## remove the local test database container
	docker rm -f voice-agent-testdb

test-db:         ## Clinic API tests against the local test database
	TEST_DATABASE_URL=$(TEST_DB_URL) uv run pytest -m db

test-agent:      ## behaviour tests with the real LLM (slow: paced for free-tier limits)
	TEST_DATABASE_URL=$(TEST_DB_URL) uv run pytest -m llm -v

chat:            ## talk to the receptionist in text (uses SUPABASE_URL: real bookings!)
	uv run python -m agent.chat $(ARGS)

voice:           ## run the agent locally; talk to it from the Agent Console in your browser
	uv run python -m agent.main dev

simulate:        ## audio simulations of whole calls (local worker + test DB; run make testdb first)
	./scripts/simulate.sh

eval-suite:      ## the launch-threshold simulations, text mode (~60 of 350 monthly turns; make testdb first)
	MODE=text SCENARIOS=evals/simulations/launch-thresholds.yaml ./scripts/simulate.sh

eval-report:     ## launch-threshold table from finished runs: make eval-report RUNS="SR_... SR_..."
	uv run python -m evals.report $(RUNS)

token-budget:    ## what the model reads per reply: prompt vs tools vs history (make testdb first; no AI calls)
	TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:54329/app uv run python -m evals.token_budget

load-test:       ## 5 callers book the same time at once through the real tools (make testdb first; no AI calls)
	TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:54329/app uv run python -m evals.load_test

calls-report:    ## recent real calls: channel, outcome, reply latency, cost (read-only)
	uv run python -m evals.calls_report

eval-retrieval:  ## knowledge-base search hit rate on the test database (run make testdb first)
	TEST_DATABASE_URL=$(TEST_DB_URL) uv run python -m evals.retrieval.run

kb-check:        ## list the passages the knowledge base would store; no network or database
	uv run python -m ingest.kb --dry-run

kb-check-quiet:
	@uv run python -m ingest.kb --dry-run > /dev/null

ingest-kb:       ## embed changed passages + load the knowledge base into SUPABASE_DB_URL (real!)
	uv run python -m ingest.kb

keyterms:        ## rebuild agent/keyterms.json from the knowledge base
	uv run python -m ingest.keyterms

check: lint typecheck test seed-check kb-check-quiet  ## everything CI runs (except DB + Docker)

keys:            ## verify every cloud key in .env
	uv run python scripts/check_keys.py

seed-check:      ## validate the dataset, no database
	uv run python -m ingest.seed --dry-run --quiet

seed:            ## validate + load the dataset into Supabase
	uv run python -m ingest.seed

db-push:         ## apply new migrations to the linked Supabase project
	supabase db push
