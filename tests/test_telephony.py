"""Caller ID from the phone line: read, normalised, hashed. No LiveKit connection."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from livekit import rtc

from agent.telephony import caller_from_participant, hash_caller

SIP = rtc.ParticipantKind.PARTICIPANT_KIND_SIP


def _participant(kind: Any, **attributes: str) -> Any:
    return SimpleNamespace(kind=kind, attributes=attributes)


def test_a_phone_caller_gives_channel_and_number() -> None:
    p = _participant(SIP, **{"sip.phoneNumber": "+971 50 777 1243"})
    assert caller_from_participant(p) == ("pstn", "+971507771243")


def test_a_withheld_number_is_unknown_not_invented() -> None:
    assert caller_from_participant(_participant(SIP, **{"sip.phoneNumber": "anonymous"})) == (
        "pstn",
        None,
    )
    assert caller_from_participant(_participant(SIP)) == ("pstn", None)


def test_a_browser_caller_has_no_number() -> None:
    standard = rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD
    assert caller_from_participant(_participant(standard)) == ("webrtc", None)


def test_the_stored_hash_is_stable_keyed_and_not_the_number() -> None:
    a = hash_caller("+971507771243", "key-1")
    assert a == hash_caller("+971507771243", "key-1")  # same caller, same id
    assert a != hash_caller("+971507771243", "key-2")  # useless without the key
    assert a is not None and "507771243" not in a
    assert hash_caller("+971507771243", None) is None  # no key: store nothing
    assert hash_caller(None, "key-1") is None
