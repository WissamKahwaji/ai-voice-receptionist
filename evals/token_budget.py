"""What the model reads on every reply, split into prompt, tool list and history.

    make token-budget            (local test database only; no AI calls, costs nothing)

A scripted booking call (the most common call) runs through the real tools
against the test database. Each time the model would be asked for a reply,
we count what it would be sent: the instructions, the tool descriptions and
the conversation so far, tool results included. Tokens are estimated at 4
characters each; the split and the before/after change are what matter.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from livekit.agents.llm import ToolContext

from agent import prompts
from agent.clinic_api import ClinicAPI
from agent.receptionist import CallState, Receptionist, prompt_values
from agent.sql_transport import SqlTransport

CHARS_PER_TOKEN = 4
DUBAI = ZoneInfo("Asia/Dubai")


class Call:
    """Just enough of a RunContext for the tools, plus the history the model sees."""

    def __init__(self, caller_number: str = "+971501234567") -> None:
        self.userdata = CallState(call_id=None, caller_number=caller_number)
        self.result: dict[str, Any] = {}
        self.items: list[Any] = []
        self.session = SimpleNamespace(history=SimpleNamespace(items=self.items))
        self.history: list[str] = []
        self.sent: list[int] = []  # history size each time the model is asked

    def _message(self, role: str, text: str) -> None:
        self.items.append(
            SimpleNamespace(
                type="message",
                role=role,
                id=f"m{len(self.items)}",
                text_content=text,
                interrupted=False,
            )
        )
        self.history.append(json.dumps({"role": role, "content": text}, ensure_ascii=False))

    def caller(self, text: str) -> None:
        self._message("user", text)

    def agent(self, text: str) -> None:
        self.sent.append(sum(map(len, self.history)))
        self._message("assistant", text)

    async def tool(self, name: str, coro: Any, **args: Any) -> Any:
        self.sent.append(sum(map(len, self.history)))  # the reply that calls the tool
        out = await coro
        self.history.append(json.dumps({"name": name, "arguments": args}))
        self.history.append(out)
        return json.loads(out)


async def booking_call(
    agent: Receptionist, name: str = "Sara Ali", mobile: str = "050 123 4567"
) -> Call:
    """A caller books the first free check-up three days from now (evals/load_test.py
    runs five of these at once)."""
    first_name = name.split()[0]
    c = Call("+971" + mobile.replace(" ", "")[1:])
    c.caller("Hi, I'd like to book a check-up and cleaning please.")
    await c.tool("list_services", agent.list_services(c))
    day = datetime.now(DUBAI).date() + timedelta(days=3)
    while day.weekday() == 4:  # the clinic is closed on Fridays
        day += timedelta(days=1)
    slots = await c.tool(
        "find_available_slots",
        agent.find_available_slots(c, "SV-001", day.isoformat(), None, None, None, None),
        service_code="SV-001",
        date_from=day.isoformat(),
    )
    first = slots["slots"][0]
    c.agent(
        f"I have {first['weekday']} at {first['time']} with {first['dentist']}, or two "
        "other times. Which suits you?"
    )
    c.caller("The first one is fine.")
    c.agent("Great. What's the patient's full name?")
    c.caller(f"{name}.")
    c.agent(
        f"Thank you, {first_name}. Which mobile number should we use? "
        "Is it the one you're calling from?"
    )
    c.caller(f"Yes, {mobile}.")
    c.agent(f"And {first_name}'s date of birth?")
    c.caller("17 May 1990.")
    await c.tool(
        "book_appointment",
        agent.book_appointment(c, first["slot_id"], name, mobile, "1990-05-17"),
        slot_id=first["slot_id"],
    )
    c.agent(f"{name}, check-up, at that time, mobile {mobile}. Shall I book it?")
    c.caller("Yes please.")
    c.result = await c.tool("confirm_pending_action", agent.confirm_pending_action(c))
    c.agent("You're booked. We'll see you then. Anything else?")
    c.caller("No, thank you. Bye.")
    c.agent(f"Goodbye, {first_name}!")
    return c


async def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        print("TEST_DATABASE_URL is not set: run `make testdb` first.", file=sys.stderr)
        return 1
    instructions = prompts.render(prompt_values(None, "+971501234567"))
    agent = Receptionist(ClinicAPI(SqlTransport(url), "DXB-DC-0001"), instructions, greet=False)
    tools = json.dumps(ToolContext(agent.tools).parse_function_tools("openai"))
    call = await booking_call(agent)

    def tok(chars: float) -> int:
        return round(chars / CHARS_PER_TOKEN)

    replies = len(call.sent)
    history = sum(call.sent) / replies
    total = len(instructions) + len(tools) + history
    print(f"Booking call: {replies} model requests, about {tok(total):,} tokens each on average")
    for label, chars in (
        ("instructions", len(instructions)),
        ("tool descriptions", len(tools)),
        ("conversation so far", history),
    ):
        print(f"  {label:20} {tok(chars):6,}  ({chars / total:.0%})")
    print(f"  {'last request':20} {tok(len(instructions) + len(tools) + call.sent[-1]):6,}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
