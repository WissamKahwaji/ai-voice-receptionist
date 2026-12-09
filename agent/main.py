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
import os
from collections.abc import Callable
from typing import Any

from dotenv import load_dotenv
from livekit.agents import (
    AgentServer,
    AgentSession,
    ConversationItemAddedEvent,
    JobContext,
    cli,
    stt,
    tts,
)
from livekit.agents.simulation import SimulationContext
from livekit.protocol.agent_simulation import SimulationMode

from agent import prompts
from agent.clinic_api import ClinicAPI, ClinicAPIError, SupabaseTransport, build_clinic_api
from agent.config import Settings, get_settings
from agent.costs import latency_summary, summarize
from agent.embeddings import build_embedder
from agent.handoff import build_transfer_tool
from agent.limits import TOO_MANY_CALLS, CallGuard
from agent.llm import build_llm
from agent.notify import build_notifier
from agent.receptionist import CallState, Receptionist, call_outcome, start_call
from agent.simulation_grading import grade_final_state
from agent.speech import Language
from agent.sql_transport import SqlTransport
from agent.telemetry import call_metadata, setup_tracing
from agent.telephony import caller_from_participant, hash_caller
from agent.voice import language_models, voice_session_kwargs

logger = logging.getLogger("receptionist")

server = AgentServer()


# AGENT_NAME empty (production): join every new room. A name (local simulation
# runs) means the worker only joins rooms explicitly dispatched to it.
@server.rtc_session(
    agent_name=os.environ.get("AGENT_NAME", ""), on_simulation_end=grade_final_state
)
async def entrypoint(ctx: JobContext) -> None:
    """Called once per call (a LiveKit "job"). Each call gets its own process,
    so one crashed call can't take down the others."""
    settings = get_settings()
    api, transport = _clinic_api(ctx, settings)

    # A phone caller's number comes from the SIP participant (agent/telephony.py).
    await ctx.connect()
    channel, caller_number = caller_from_participant(await ctx.wait_for_participant())
    key = settings.caller_hash_key
    state, instructions = await start_call(
        api,
        channel=channel,
        caller_number=caller_number,
        caller_hash=hash_caller(caller_number, key.get_secret_value() if key else None),
        room=ctx.room.name,
    )
    logger.info("call started", extra={"room": ctx.room.name, "call_id": state.call_id})

    session = AgentSession[CallState](
        llm=build_llm(settings), userdata=state, **voice_session_kwargs(settings)
    )
    _log_turn_latency(session, call_id=state.call_id)

    sim = ctx.simulation_context()
    tracer = setup_tracing(
        settings,
        call_metadata(
            call_id=state.call_id,
            room=ctx.room.name,
            clinic=settings.clinic_external_id,
            prompt_version=prompts.RECEPTIONIST_VERSION,
            environment="simulation" if sim else os.environ.get("AGENT_ENV", "production"),
        ),
    )

    async def _end_call() -> None:
        await _record_call_end(api, session, state)
        if tracer is not None:
            tracer.force_flush()  # the batch processor holds the last spans in memory

    # Registered before transport.aclose's turn comes: shutdown callbacks run in
    # order, and the record must be written while the connection is still open.
    ctx.add_shutdown_callback(_end_call)
    embedder = build_embedder(settings)
    if embedder is not None:
        ctx.add_shutdown_callback(embedder.aclose)
    ctx.add_shutdown_callback(transport.aclose)
    transfer = build_transfer_tool(settings)
    # A simulated caller's message must never email the real front desk.
    notifier = None if sim else build_notifier(settings)
    if notifier is not None:
        ctx.add_shutdown_callback(notifier.aclose)  # lets an alert in flight finish
    receptionist = Receptionist(
        api,
        instructions,
        greet=not state.over_limit,
        embedder=embedder,
        extra_tools=[transfer] if transfer else None,
        language_models=_language_models(settings, sim),
        notifier=notifier,
    )
    await session.start(agent=receptionist, room=ctx.room)
    if sim is not None:
        return  # simulated callers pace themselves; limits would only add noise
    guard = CallGuard(session, hang_up=ctx.delete_room, language=lambda: state.language)
    ctx.add_shutdown_callback(guard.aclose)
    if state.over_limit:
        await guard.end("too many calls", TOO_MANY_CALLS)
    else:
        guard.start()


def _language_models(
    settings: Settings, sim: SimulationContext | None
) -> Callable[[Language], tuple[stt.STT[Any], tts.TTS[Any]] | None] | None:
    """How switch_language gets new ears and a voice. A text simulation has neither,
    so there the switch only changes the call's language."""
    models = language_models(settings)
    if models is None:
        return None
    if sim is not None and sim.simulation_mode != SimulationMode.SIMULATION_MODE_AUDIO:
        return lambda _language: None
    return models


async def _record_call_end(
    api: ClinicAPI, session: AgentSession[CallState], state: CallState
) -> None:
    """Write how the call ended to the calls table. Never raises: a failed
    record must not turn a finished call into a crashed job."""
    turns = sum(
        1 for item in session.history.items if item.type == "message" and item.role == "user"
    )
    outcome = call_outcome(state, turns)
    usage, cost = summarize(list(session.usage.model_usage))
    usage.update(latency_summary(state.reply_latencies))
    logger.info(
        "call ended",
        extra={"call_id": state.call_id, "outcome": outcome, "turns": turns, "cost_usd": cost},
    )
    if state.call_id is None:
        return  # the Clinic API was down at the start: there's no row to update
    try:
        await api.end_call(state.call_id, outcome, turns, usage, cost, prompts.RECEPTIONIST_VERSION)
    except ClinicAPIError as exc:
        logger.error("could not record the call's end: %s", exc)


def _clinic_api(
    ctx: JobContext, settings: Settings
) -> tuple[ClinicAPI, SupabaseTransport | SqlTransport]:
    """Real callers reach the clinic's data; simulated callers only ever reach a test
    database. A simulation with no test database refuses to start, so a simulation
    pointed at the deployed agent can't book into the real diary."""
    if ctx.simulation_context() is None:
        return build_clinic_api(settings)
    db_url = os.environ.get("SIMULATION_DATABASE_URL")
    if not db_url:
        raise RuntimeError(
            "simulation without SIMULATION_DATABASE_URL: refusing to use the clinic's real data"
        )
    transport = SqlTransport(db_url)
    return ClinicAPI(transport, settings.clinic_external_id), transport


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
        if item.role == "assistant" and "e2e_latency" in latency:
            # Kept for the calls table, so phone and browser calls can be compared in SQL.
            session.userdata.reply_latencies.append(latency["e2e_latency"])


def main() -> None:
    # The LiveKit CLI reads LIVEKIT_URL/KEY/SECRET from the environment. Locally
    # they live in .env; on LiveKit Cloud they're injected and .env doesn't exist.
    # override=False: a real environment variable always wins over the file.
    load_dotenv(override=False)
    cli.run_app(server)


if __name__ == "__main__":
    main()
