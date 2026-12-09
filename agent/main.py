"""Agent worker entrypoint.

Phase 1 gave the receptionist its brain (prompt, tools, Clinic API). Phase 2
gives it ears and a voice (agent/voice.py): it now answers spoken calls in a
LiveKit room, and typed chat still works in the same session.

Run locally:   make voice   (agent.main dev; talk to it from the Agent Console in the browser)
In the cloud:  the Dockerfile runs `python -m agent.main start`.
No LiveKit at all: `make chat` (agent/chat.py), text only.
"""

from __future__ import annotations

import logging

from dotenv import load_dotenv
from livekit.agents import AgentServer, AgentSession, ConversationItemAddedEvent, JobContext, cli

from agent.clinic_api import build_clinic_api
from agent.config import get_settings
from agent.llm import build_llm
from agent.receptionist import CallState, Receptionist, start_call
from agent.voice import voice_session_kwargs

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

    session = AgentSession[CallState](
        llm=build_llm(settings), userdata=state, **voice_session_kwargs(settings)
    )
    _log_turn_latency(session, call_id=state.call_id)
    await session.start(agent=Receptionist(api, instructions), room=ctx.room)


# Latency per reply, in our own logs (LiveKit Cloud's Agent insights shows the
# same numbers as charts). Seconds; absent when a stage didn't run.
_LATENCY_KEYS = (
    "e2e_latency",
    "end_of_turn_delay",
    "transcription_delay",
    "llm_node_ttft",
    "tts_node_ttfb",
)


def _log_turn_latency(session: AgentSession[CallState], *, call_id: str | None) -> None:
    @session.on("conversation_item_added")
    def _on_item(ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if item.type != "message":
            return
        # Caller messages carry the listening side (end of turn, transcription),
        # agent messages the answering side (LLM, TTS, end to end).
        metrics = item.metrics or {}
        latency = {k: round(v, 3) for k in _LATENCY_KEYS if isinstance(v := metrics.get(k), float)}
        if latency:
            logger.info("turn latency", extra={"call_id": call_id, "role": item.role, **latency})


def main() -> None:
    # The LiveKit CLI reads LIVEKIT_URL/KEY/SECRET from the environment. Locally
    # they live in .env; on LiveKit Cloud they're injected and .env doesn't exist.
    # override=False: a real environment variable always wins over the file.
    load_dotenv(override=False)
    cli.run_app(server)


if __name__ == "__main__":
    main()
