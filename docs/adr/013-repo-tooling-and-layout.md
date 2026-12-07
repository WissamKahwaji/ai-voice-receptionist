# ADR-013: Repo tooling and layout

- **Status:** Accepted
- **Date:** 2026-12-07

- **Context.** Phase 0 needs a repo that a reviewer trusts on sight: one command to install, one to check, the same results on a laptop, in CI and in the Docker image. The design doc (section 16) suggests a layout with an `api/` folder for Supabase.
- **Decision.**
  - **uv** for Python versions, virtualenvs, dependencies and the lockfile (`uv.lock`).
  - **ruff** for formatting and linting, **mypy --strict** for types, **pytest** for tests, **pre-commit** to run them before every commit, **GitHub Actions** to run them on every push.
  - Tool versions come from `uv.lock`; pre-commit calls `uv run ruff` / `uv run mypy` (local hooks) so the editor, the hook and CI can never disagree.
  - Supabase lives in **`supabase/`** at the repo root (not `api/` as sketched in the design doc), because that is where the Supabase CLI looks by default. Migrations: `supabase/migrations/`; Edge Functions (Phase 1): `supabase/functions/`.
- **Alternatives.** Poetry or pip-tools (slower, and need a separate tool for Python versions); black + isort + flake8 (three tools for what ruff does alone); `api/` with `--workdir` flags on every Supabase command (fights the tool's convention for no gain).
- **Consequences.** ➕ `uv sync` gives an identical environment everywhere; one config file (`pyproject.toml`); fast checks (seconds). ➖ uv and ruff are younger than pip and flake8 (both are now widely used, and easy to swap out later). ➖ The folder name differs from the design doc's sketch: this ADR is the record of why.
