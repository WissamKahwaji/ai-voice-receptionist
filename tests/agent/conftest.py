"""Fixtures for agent behaviour tests: the real agent, the real LLM, the test database.

Run with `make test-agent`. They need GROQ_API_KEY (in .env) and the local test
database (`make testdb`). They are slow on purpose: Groq's free tier allows
8,000 tokens per minute and each agent turn sends ~2,500, so the session is
told to wait and retry on HTTP 429 instead of failing. Expect ~10 minutes.

What runs for real here: prompt, tool schemas, tool code, CallState, the
Clinic API SQL. What doesn't: audio. Bookings land in the throwaway database,
so tests assert on rows, not only on what the agent *said*.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from livekit.agents import AgentSession, APIConnectOptions, llm
from livekit.agents.voice.agent_session import SessionConnectOptions
from livekit.plugins import groq

from agent.clinic_api import ClinicAPI, Transport
from agent.config import get_settings
from agent.receptionist import CallState, Receptionist, start_call
from tests.agent.sql_transport import SqlTransport

CLINIC = "DXB-DC-0001"
# A different, larger model grades the replies: it has its own rate-limit
# bucket on Groq and doesn't share the agent model's blind spots.
JUDGE_MODEL = "openai/gpt-oss-120b"
# Wait out free-tier rate limits (HTTP 429) instead of failing the test.
PATIENT = SessionConnectOptions(llm_conn_options=APIConnectOptions(max_retry=10, retry_interval=6))

StartSession = Callable[..., Awaitable[AgentSession[CallState]]]


@pytest.fixture(scope="session")
def db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set (run `make testdb`, then `make test-agent`)")
    return url


@pytest.fixture(scope="session")
def groq_key() -> str:
    key = get_settings().groq_api_key
    if key is None:
        pytest.skip("GROQ_API_KEY not set")
    return key.get_secret_value()


@pytest.fixture
async def judge(groq_key: str) -> AsyncIterator[llm.LLM[Any]]:
    async with groq.LLM(model=JUDGE_MODEL, api_key=groq_key) as model:
        yield model


@pytest.fixture
def transport(db_url: str) -> SqlTransport:
    return SqlTransport(db_url)


@pytest.fixture
async def start(groq_key: str, transport: SqlTransport) -> AsyncIterator[StartSession]:
    """Start a receptionist session. Pass `tool_transport=` to swap the backend the
    tools use (e.g. one that is down), while call setup still uses the real DB."""
    sessions: list[AgentSession[CallState]] = []
    # Only the configured Groq model, no Gemini fallback: a fallback would
    # hide exactly the failures these tests exist to catch.
    model = groq.LLM(model=get_settings().groq_model, api_key=groq_key)

    async def _start(
        *, tool_transport: Transport | None = None, caller_number: str | None = None
    ) -> AgentSession[CallState]:
        state, instructions = await start_call(
            ClinicAPI(transport, CLINIC), channel="text", caller_number=caller_number
        )
        tools_api = ClinicAPI(tool_transport or transport, CLINIC)
        session = AgentSession[CallState](llm=model, userdata=state, conn_options=PATIENT)
        await session.start(Receptionist(tools_api, instructions, greet=False))
        sessions.append(session)
        return session

    yield _start
    for s in sessions:
        await s.aclose()
    await model.aclose()
