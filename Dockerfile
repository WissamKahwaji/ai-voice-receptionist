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
COPY --chown=appuser:appuser README.md ./
COPY --chown=appuser:appuser agent/ agent/
COPY --chown=appuser:appuser ingest/ ingest/
RUN uv sync --locked --no-dev

# No model downloads needed: the VAD and the local fallback turn detector ship
# inside the livekit-agents wheel, and the agent server preloads them once.

# No `chown -R /app`: the app only needs to READ its files, and a chown layer
# would copy the whole virtualenv again (it doubled the image size).
USER appuser
ENV PATH="/app/.venv/bin:$PATH"

CMD ["python", "-m", "agent.main", "start"]
