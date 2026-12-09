"""Who is calling: the phone line's caller ID, kept honest.

A phone call reaches the agent as a SIP participant whose attributes carry the
number it was dialled from (`sip.phoneNumber`). We use it for two things only:

  * The prompt shows it as "unverified", so the agent can offer it as the
    callback number ("shall we call you back on the number you're calling
    from?"). Caller ID can be spoofed, so it never proves who someone is:
    verify_caller still needs the date of birth.
  * The `calls` table gets a keyed hash of it, never the number itself (design
    §14). Same caller, same hash, so repeat callers can be counted without
    analytics holding phone numbers. A plain SHA-256 of a phone number is
    reversible by trying every number, which is why the hash is keyed (HMAC)
    with a secret the database never sees.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from livekit import rtc

PHONE_ATTRIBUTE = "sip.phoneNumber"


def caller_from_participant(participant: rtc.RemoteParticipant) -> tuple[str, str | None]:
    """("pstn", "+9715...") for a phone caller, ("webrtc", None) for anyone else."""
    if participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
        return "webrtc", None
    raw = participant.attributes.get(PHONE_ATTRIBUTE, "")
    digits = re.sub(r"\D", "", raw)
    # Withheld or anonymous numbers arrive empty or as words; keep "unknown".
    return "pstn", f"+{digits}" if len(digits) >= 7 else None


def hash_caller(number: str | None, key: str | None) -> str | None:
    """A stable, non-reversible id for a caller number. None without a key: better
    no value than a guessable one."""
    if number is None or not key:
        return None
    digest = hmac.new(key.encode(), number.encode(), hashlib.sha256).hexdigest()
    return f"h:{digest[:32]}"
