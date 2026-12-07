# Agent worker image. LiveKit Cloud builds and runs this on `lk agent create/deploy`;
# CI builds it on every push so a broken image is caught before deploy.

# uv's official image = Python + uv, nothing else. "slim" keeps it small.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

# Never run as root: if the process is compromised, it can't own the container.
ARG UID=10001
RUN adduser --disabled-password --gecos "" --home /home/appuser --uid "${UID}" appuser

WORKDIR /app

# 1) Dependencies first, in their own layer. This layer is cached and only
#    rebuilds when pyproject.toml or uv.lock change, not on every code edit.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# 2) Then our code (changes often, so it goes last).
COPY README.md ./
COPY agent/ agent/
COPY ingest/ ingest/
RUN uv sync --locked --no-dev

# Phase 2 adds: RUN uv run python -m agent.main download-files
# (pre-downloads the Silero VAD and turn-detector weights into the image,
#  so the first call doesn't wait for a download.)

RUN chown -R appuser:appuser /app
USER appuser
ENV PATH="/app/.venv/bin:$PATH"

CMD ["python", "-m", "agent.main", "start"]
