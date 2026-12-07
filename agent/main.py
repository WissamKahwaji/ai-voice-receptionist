"""Agent worker entrypoint.

Phase 0 ships only the *shape* of the worker so that Docker, CI and
`lk agent create` have something real to build and run. The voice pipeline
(VAD, turn detector, Deepgram STT, Groq LLM, Aura-2 TTS) is wired in Phase 2;
the prompt and tools in Phase 1.

Run locally:   uv run python -m agent.main dev
In the cloud:  the Dockerfile runs `python -m agent.main start`.
"""

from __future__ import annotations

import logging

from livekit.agents import AgentServer, JobContext, cli

from agent.config import get_settings

logger = logging.getLogger("receptionist")

server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    """Called once per call (a LiveKit "job"). Each call gets its own process,
    so one crashed call can't take down the others."""
    settings = get_settings()
    logger.info(
        "call started",
        extra={"room": ctx.room.name, "clinic": settings.clinic_external_id},
    )
    await ctx.connect()
    # Phase 2: build AgentSession(stt=..., llm=..., tts=..., vad=..., turn_detection=...)
    logger.warning("Phase 0 stub: no voice pipeline yet; disconnecting.")
    ctx.shutdown(reason="phase-0-stub")


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    main()
