"""Grade a simulated call on what it actually did, not only on what was said.

The simulator's judge reads the transcript. A polished conversation can still
book the wrong thing: in Phase 2 a caller chose 10:00, the agent booked 09:00,
and the transcript judge passed it. This check reads the receipts our own code
kept when the Clinic API confirmed a write (CallState.receipts) and fails the
simulation when they don't match the scenario's `expect`:

    userdata:
      expect:
        outcome: booked          # the call's outcome (agent.receptionist.call_outcome)
        writes: 1                # how many confirmed writes (default: any)
        receipt:                 # every key must match the last receipt (case-insensitive,
          time: "16:00"          # substring), e.g. the slot the caller chose
          mobile: "0559876543"

It can only fail a simulation, never pass one the judge failed (LiveKit ANDs the two).
A scenario without `expect` is graded on the conversation alone.
"""

from __future__ import annotations

import logging
from typing import Any

from livekit.agents import SimulationContext

from agent.receptionist import CallState, call_outcome

logger = logging.getLogger("receptionist.simulation")


def check_expectations(state: CallState, caller_turns: int, expect: dict[str, Any]) -> str | None:
    """The reason the call's end state is wrong, or None if it matches."""
    outcome = call_outcome(state, caller_turns)
    if "outcome" in expect and outcome != expect["outcome"]:
        return f"outcome was {outcome!r}, expected {expect['outcome']!r}"
    if "writes" in expect and len(state.receipts) != expect["writes"]:
        return f"{len(state.receipts)} confirmed writes, expected {expect['writes']}"
    wanted = expect.get("receipt") or {}
    if wanted:
        if not state.receipts:
            return "no confirmed write to check"
        last = state.receipts[-1]
        for key, value in wanted.items():
            actual = _flatten(last).get(key)
            if actual is None or str(value).lower() not in str(actual).lower():
                return f"{key} was {actual!r}, expected {value!r}"
    return None


def _flatten(receipt: dict[str, Any]) -> dict[str, Any]:
    """A reschedule's read-back nests the new slot under "to"; grade on that."""
    flat = dict(receipt)
    if isinstance(receipt.get("to"), dict):
        flat.update(receipt["to"])
    return flat


async def grade_final_state(ctx: SimulationContext) -> None:
    expect = (ctx.userdata() or {}).get("expect")
    if not expect:
        return
    session = ctx.job_context.primary_session
    state: CallState = session.userdata
    turns = sum(
        1 for item in session.history.items if item.type == "message" and item.role == "user"
    )
    reason = check_expectations(state, turns, expect)
    if reason is not None:
        logger.warning("final state check failed: %s", reason)
        ctx.fail(reason=f"final state: {reason}")
