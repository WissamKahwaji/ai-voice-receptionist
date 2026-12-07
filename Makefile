# Short names for the commands you run every day. `make help` lists them.
# Each target is one line, so you can always see (and learn) the real command.
.PHONY: help install check fmt lint typecheck test keys seed-check seed db-push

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

test:            ## run tests
	uv run pytest

check: lint typecheck test seed-check  ## everything CI runs (except DB + Docker)

keys:            ## verify every cloud key in .env
	uv run python scripts/check_keys.py

seed-check:      ## validate the dataset, no database
	uv run python -m ingest.seed --dry-run --quiet

seed:            ## validate + load the dataset into Supabase
	uv run python -m ingest.seed

db-push:         ## apply new migrations to the linked Supabase project
	supabase db push
