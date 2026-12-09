"""Talk to the receptionist in your terminal: Phase 1's "brain in text".

    make chat                 # or: uv run python -m agent.chat
    make chat ARGS=--quiet    # hide the tool calls

Same agent, same prompt, same tools, same Clinic API as a phone call; only the
ears and mouth (STT/TTS, Phase 2) are missing. It prints every tool call and
result so you can see *why* the agent said what it said, which is most of what
debugging an agent is.

Heads-up: this talks to the database in SUPABASE_URL, so a booking you confirm
here is a real row there (in a `text` channel call). That's the point of the demo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from livekit.agents import (
    AgentSession,
    APIError,
    ConversationItemAddedEvent,
    FunctionToolsExecutedEvent,
)
from livekit.agents.llm import ChatMessage

from agent.clinic_api import build_clinic_api
from agent.config import get_settings
from agent.embeddings import build_embedder
from agent.llm import build_llm
from agent.receptionist import CallState, Receptionist, greeting, start_call

DIM, BOLD, RESET = "\033[2m", "\033[1m", "\033[0m"


def _print_events(session: AgentSession[CallState], *, quiet: bool) -> None:
    """Print the conversation as it happens, from the session's public events."""

    @session.on("conversation_item_added")
    def _message(ev: ConversationItemAddedEvent) -> None:
        if isinstance(ev.item, ChatMessage) and ev.item.role == "assistant":
            print(f"{BOLD}receptionist>{RESET} {ev.item.text_content}")

    @session.on("function_tools_executed")
    def _tools(ev: FunctionToolsExecutedEvent) -> None:
        if quiet:
            return
        for call, out in zip(ev.function_calls, ev.function_call_outputs, strict=True):
            flag = "ERROR " if out.is_error else ""
            print(f"{DIM}  -> {call.name}({call.arguments}){RESET}")
            print(f"{DIM}  <- {flag}{out.output[:400]}{RESET}")


async def chat(*, quiet: bool) -> None:
    settings = get_settings()
    api, transport = build_clinic_api(settings)
    state, instructions = await start_call(api, channel="text")
    print(f"{DIM}call {state.call_id} - type 'quit' to end{RESET}\n")

    async with (
        build_llm(settings) as model,
        AgentSession[CallState](llm=model, userdata=state) as session,
    ):
        _print_events(session, quiet=quiet)
        await session.start(
            Receptionist(api, instructions, greet=False, embedder=build_embedder(settings))
        )
        await session.say(greeting(state))  # fixed text, no LLM call
        while True:
            try:
                text = await asyncio.to_thread(input, "you> ")
            except (EOFError, KeyboardInterrupt):
                break
            if text.strip().lower() in {"quit", "exit"}:
                break
            if not text.strip():
                continue
            try:
                await session.run(user_input=text)
            except APIError as e:
                # Every model in the chain failed (usually free-tier limits).
                # Keep the chat open: the next message may well work.
                print(
                    f"{DIM}(no model could answer: {type(e).__name__}. "
                    f"Wait a minute and try again.){RESET}"
                )
    await transport.aclose()
    if not quiet and state.pending:
        print(f"{DIM}(unconfirmed action dropped: {json.dumps(state.pending.read_back)}){RESET}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chat with the receptionist in text.")
    parser.add_argument("--quiet", action="store_true", help="hide tool calls")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(chat(quiet=args.quiet))
    return 0


if __name__ == "__main__":
    sys.exit(main())
