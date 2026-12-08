"""Agent worker entrypoint.

Phase 1: the receptionist's brain (prompt, tools, Clinic API) is wired, and a
session runs in text: in a LiveKit room it answers typed chat messages, and
`python -m agent.main console --text` works locally. Phase 2 adds the ears
and voice (Silero VAD, turn detector, Deepgram STT, Aura-2 TTS) to the same
AgentSession.

For a quick terminal chat without LiveKit at all, use `make chat` (agent/chat.py).

Run locally:   uv run python -m agent.main console --text
In the cloud:  the Dockerfile runs `python -m agent.main start`.
"""

from __future__ import annotations

import logging

from livekit.agents import AgentServer, AgentSession, JobContext, cli

from agent.clinic_api import build_clinic_api
from agent.config import get_settings
from agent.llm import build_llm
from agent.receptionist import CallState, Receptionist, start_call

logger = logging.getLogger("receptionist")

server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    """Called once per call (a LiveKit "job"). Each call gets its own process,
    so one crashed call can't take down the others."""
    settings = get_settings()
    api, transport = build_clinic_api(settings)
    ctx.add_shutdown_callback(transport.aclose)

    # Phase 1 is WebRTC/text only; Phase 5 reads the caller's number from SIP.
    state, instructions = await start_call(api, channel="webrtc", room=ctx.room.name)
    logger.info("call started", extra={"room": ctx.room.name, "call_id": state.call_id})

    session = AgentSession[CallState](llm=build_llm(settings), userdata=state)
    await session.start(agent=Receptionist(api, instructions), room=ctx.room)


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    main()
