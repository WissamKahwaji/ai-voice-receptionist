"""Handing a caller to a person: a warm transfer when we can, a callback when we can't.

A warm transfer (LiveKit's WarmTransferTask) puts the caller on hold, dials a
member of staff, briefs them from the conversation, then joins the two. It
needs an *outbound* phone line (a SIP trunk). LiveKit's free phone number is
inbound-only, so on our free setup the tool isn't offered at all and the agent
takes a message instead (the prompt's take_message rule). Enabling transfers
later is configuration only: STAFF_TRANSFER_NUMBER + SIP_OUTBOUND_TRUNK_ID.

When the transfer doesn't connect (nobody answers within the ringing timeout,
or the line fails), the tool says so and the agent falls back to a message, so
a caller who asked for a person never hits a dead end.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from livekit.agents import RunContext, ToolError, function_tool
from livekit.agents.llm import Tool

from agent.config import Settings

logger = logging.getLogger("receptionist.handoff")

RINGING_TIMEOUT_S = 20.0


def _warm_transfer_task(**kwargs: Any) -> Any:
    # Imported here: it's a beta module, and the tests replace this function.
    from livekit.agents.beta.workflows import WarmTransferTask

    return WarmTransferTask(**kwargs)


def build_transfer_tool(settings: Settings) -> Tool | None:
    """The transfer_to_staff tool, or None when no outbound line is configured."""
    number, trunk = settings.staff_transfer_number, settings.sip_outbound_trunk_id
    if not number or not trunk:
        return None

    @function_tool
    async def transfer_to_staff(context: RunContext[Any], reason: str) -> str:
        """Connect the caller to a member of clinic staff now. Use it when the caller asks
        for a person. Tell them you're connecting them before you call it. If it reports
        NO_ANSWER, offer to take a message instead.

        Args:
            reason: What the caller needs, in a few words, for the staff member.
        """
        try:
            await _warm_transfer_task(
                sip_call_to=number,
                sip_trunk_id=trunk,
                ringing_timeout=RINGING_TIMEOUT_S,
                chat_ctx=context.session.history,
                extra_instructions=f"The caller needs: {reason}",
            )
        except ToolError as exc:  # nobody answered, or the line failed
            logger.warning("transfer did not connect: %s", exc)
            return json.dumps({"status": "NO_ANSWER", "next": "offer take_message"})
        context.userdata.completed.append("handoff")
        return json.dumps({"status": "CONNECTED"})

    return transfer_to_staff
