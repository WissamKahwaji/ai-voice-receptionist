"""The tools' own rules, deterministically: no LLM, no network, no database.

These prove what CODE guarantees regardless of what the model says: an unoffered
slot can't be booked, nothing is written before the caller answers a read-back,
a retry reuses the idempotency key, the patient token never reaches the model.
The behaviour tests (tests/agent/) prove the model uses the tools well; these
prove that even when it doesn't, the damage is contained.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from livekit.agents import ToolError

from agent.clinic_api import ClinicAPI, ClinicAPIUnavailable
from agent.receptionist import CallState, Receptionist

SLOT = {
    "slot_id": "DR-01_20261209T1300",
    "date": "2026-12-09",
    "weekday": "Wednesday",
    "time": "13:00",
    "dentist": "Dr. Layla Haddad",
    "dentist_id": "DR-01",
}
APPT = {
    "appointment_id": "1b8f6c2e-0000-4000-8000-000000000001",
    "service": "New patient consultation & exam",
    "service_code": "SV-001",
    "date": "2026-12-10",
    "weekday": "Thursday",
    "time": "10:00",
    "dentist": "Dr. Layla Haddad",
    "late_change_fee_aed": None,
}


class FakeTransport:
    """Canned answers per function name; records every call."""

    def __init__(self, answers: dict[str, Any | Callable[[dict[str, Any]], Any]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, fn: str, params: dict[str, Any], *, retry: bool) -> Any:
        self.calls.append((fn, params))
        answer = self.answers[fn]
        if isinstance(answer, Exception):
            raise answer
        return answer(params) if callable(answer) else answer


class Conversation:
    """Just enough of RunContext for a tool: userdata plus the session's history."""

    def __init__(self, state: CallState) -> None:
        self.userdata = state
        self._items: list[Any] = []
        self.session = SimpleNamespace(history=SimpleNamespace(items=self._items))
        self.caller_says("hello, it's Sara Ali, my mobile is 050 123 4567")

    def caller_says(self, text: str) -> None:
        self._say("user", text)

    def agent_says(self, text: str, *, interrupted: bool = False) -> None:
        self._say("assistant", text, interrupted=interrupted)

    def _say(self, role: str, text: str, *, interrupted: bool = False) -> None:
        self._items.append(
            SimpleNamespace(
                type="message",
                role=role,
                id=f"msg_{len(self._items)}",
                text_content=text,
                interrupted=interrupted,
            )
        )


def _setup(answers: dict[str, Any]) -> tuple[Receptionist, FakeTransport, Conversation]:
    transport = FakeTransport(answers)
    agent = Receptionist(ClinicAPI(transport, "DXB-DC-0001"), "test instructions", greet=False)
    return agent, transport, Conversation(CallState(call_id="call-1"))


async def _offer_slot(agent: Receptionist, convo: Conversation) -> None:
    await agent.find_available_slots(convo, "SV-001", "2026-12-09")


SLOTS_ANSWER = {"service": {"code": "SV-001"}, "slots": [SLOT], "result": "OK"}


async def test_cannot_book_a_slot_that_was_never_offered() -> None:
    agent, transport, convo = _setup({})
    with pytest.raises(ToolError, match="find_available_slots"):
        await agent.book_appointment(
            convo, "DR-01_20261209T0900", "Sara Ali", "0501234567", "1990-05-17"
        )
    assert transport.calls == []


async def test_booking_waits_for_the_callers_answer() -> None:
    agent, transport, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    out = json.loads(
        await agent.book_appointment(
            convo, SLOT["slot_id"], "Sara Ali", "050 123 4567", "1990-05-17"
        )
    )
    assert out["status"] == "AWAITING_CONFIRMATION"
    assert out["read_back"]["time"] == "13:00"

    # Same turn: the model tries to confirm before the caller heard anything.
    with pytest.raises(ToolError, match="not answered"):
        await agent.confirm_pending_action(convo)
    assert [fn for fn, _ in transport.calls] == ["find_available_slots"]  # nothing written

    convo.agent_says("Sara Ali, 1 PM Wednesday, 050 123 4567. Shall I book it?")
    convo.caller_says("yes, that's right")
    booked = json.loads(await agent.confirm_pending_action(convo))
    assert booked["result"] == "BOOKED"
    assert transport.calls[-1][1]["p_patient_phone"] == "+971501234567"  # stored in one format
    fn, params = transport.calls[-1]
    assert fn == "book_appointment"
    assert params["p_service_code"] == "SV-001"  # from the offered slot, not the model
    assert params["p_idempotency_key"].startswith("call-1:")

    with pytest.raises(ToolError, match="Nothing is waiting"):
        await agent.confirm_pending_action(convo)  # a second "yes" books nothing twice


async def test_slot_taken_keeps_the_action_and_offers_alternatives() -> None:
    alt = {**SLOT, "slot_id": "DR-01_20261209T1400", "time": "14:00"}
    agent, _, convo = _setup(
        {
            "find_available_slots": SLOTS_ANSWER,
            "book_appointment": {"error": "SLOT_TAKEN", "alternatives": [alt]},
        }
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.agent_says("Sara Ali, 050 123 4567. Shall I book it?")
    convo.caller_says("yes")
    out = json.loads(await agent.confirm_pending_action(convo))
    assert out["error"] == "SLOT_TAKEN"
    assert convo.userdata.pending is not None
    # The alternative is now bookable, for the same service.
    assert convo.userdata.offered_slots[alt["slot_id"]]["service_code"] == "SV-001"


async def test_a_correction_needs_a_new_confirmation() -> None:
    agent, _, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.caller_says("actually my name is spelled Sarah")
    await agent.book_appointment(convo, SLOT["slot_id"], "Sarah Ali", "0501234567", "1990-05-17")
    with pytest.raises(ToolError, match="not answered"):
        await agent.confirm_pending_action(convo)  # the corrected version wasn't read back yet


async def test_patient_token_never_reaches_the_model() -> None:
    agent, _, convo = _setup(
        {"verify_caller": {"verified": True, "patient_token": "s3cret", "first_names": ["Sara"]}}
    )
    out = await agent.verify_caller(convo, "0501234567", "1990-05-17")
    assert "s3cret" not in out
    assert convo.userdata.patient_token == "s3cret"


async def test_appointments_need_verification_and_use_short_refs() -> None:
    agent, transport, convo = _setup({"lookup_appointments": {"appointments": [APPT]}})
    with pytest.raises(ToolError, match="not verified"):
        await agent.list_my_appointments(convo)
    assert transport.calls == []

    convo.userdata.patient_token = "tok"
    out = json.loads(await agent.list_my_appointments(convo))
    assert out["appointments"][0]["ref"] == "A1"
    assert "appointment_id" not in out["appointments"][0]


async def test_cancel_sends_the_real_id_behind_the_ref() -> None:
    agent, transport, convo = _setup(
        {
            "lookup_appointments": {"appointments": [APPT]},
            "cancel_appointment": {"result": "CANCELLED", "appointment_id": APPT["appointment_id"]},
        }
    )
    convo.userdata.patient_token = "tok"
    await agent.list_my_appointments(convo)
    await agent.cancel_appointment(convo, "a1")
    convo.agent_says("Cancel your 1 PM on Wednesday?")
    convo.caller_says("yes please cancel")
    out = json.loads(await agent.confirm_pending_action(convo))
    assert out == {"result": "CANCELLED"}  # uuid stripped from what the model sees
    assert transport.calls[-1][1]["p_appointment_id"] == APPT["appointment_id"]
    assert transport.calls[-1][1]["p_patient_token"] == "tok"


async def test_reschedule_must_keep_the_same_service() -> None:
    agent, _, convo = _setup(
        {
            "lookup_appointments": {"appointments": [APPT]},
            "find_available_slots": {**SLOTS_ANSWER, "service": {"code": "SV-010"}},
        }
    )
    convo.userdata.patient_token = "tok"
    await agent.list_my_appointments(convo)
    await _offer_slot(agent, convo)  # a cleaning slot, but the appointment is an exam
    with pytest.raises(ToolError, match="different service"):
        await agent.reschedule_appointment(convo, "A1", SLOT["slot_id"])


async def test_system_down_becomes_an_honest_instruction() -> None:
    agent, _, convo = _setup({"list_services": ClinicAPIUnavailable("UNAVAILABLE")})
    with pytest.raises(ToolError, match="offer to take a message"):
        await agent.list_services(convo)


async def test_bad_dates_are_caught_before_the_api() -> None:
    agent, transport, convo = _setup({})
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        await agent.find_available_slots(convo, "SV-001", "next Tuesday")
    assert transport.calls == []


@pytest.mark.parametrize(
    ("heard", "read_back"),
    [
        ("050 123 4567", "0501234567"),
        ("0501234567", "0501234567"),
        ("+971 50 123 4567", "0501234567"),
        ("00971501234567", "0501234567"),
        ("04 123 4567", "041234567"),  # landline
    ],
)
async def test_booking_accepts_uae_numbers_in_any_format(heard: str, read_back: str) -> None:
    agent, _, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    convo.caller_says(f"my number is {heard}")
    out = json.loads(
        await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", heard, "1990-05-17")
    )
    assert out["read_back"]["mobile"] == read_back


@pytest.mark.parametrize("heard", ["050 123", "5080543", "050 123 4567 89", "", "unknown"])
async def test_an_incomplete_number_is_caught_before_the_read_back(heard: str) -> None:
    # Speech recognition can drop digits (a pause mid-number ends the turn). Catch it while
    # the caller is still giving details, not after they've agreed to the read-back.
    agent, transport, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    with pytest.raises(ToolError, match="not a complete UAE number"):
        await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", heard, "1990-05-17")
    assert convo.userdata.pending is None
    assert [fn for fn, _ in transport.calls] == ["find_available_slots"]


async def test_a_number_the_caller_never_said_is_refused() -> None:
    # First cloud call: the model booked "John Doe, 0501234567" before the caller had
    # given any details. A number has to come from the caller's own words.
    agent, _, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    with pytest.raises(ToolError, match="caller has not said"):
        await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0559876543", "1990-05-17")
    assert convo.userdata.pending is None


async def test_a_number_split_across_two_caller_messages_counts() -> None:
    agent, _, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    convo.caller_says("my phone number is 0 5 4")
    convo.caller_says("2 4 5 1 8 7 4. And my date of birth is")
    out = json.loads(
        await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0542451874", "1990-05-17")
    )
    assert out["read_back"]["mobile"] == "0542451874"


async def test_confirming_needs_a_read_back_the_caller_actually_heard() -> None:
    # Second cloud call: the read-back never played (the LLM was rate-limited), the caller
    # said "okay, I gave you my details", and the model booked. A reply only counts after
    # the agent finished speaking to them.
    agent, transport, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.caller_says("okay, I gave you the name and phone and date of birth")
    with pytest.raises(ToolError, match="not heard the details"):
        await agent.confirm_pending_action(convo)

    convo.agent_says("Sara Ali on Wednesday at", interrupted=True)  # cut off mid read-back
    convo.caller_says("yes")
    with pytest.raises(ToolError, match="not heard the details"):
        await agent.confirm_pending_action(convo)
    assert [fn for fn, _ in transport.calls] == ["find_available_slots"]


async def test_a_number_said_in_words_counts() -> None:
    # Typed chat, or a transcript that kept the words: "zero five five ... double five".
    agent, _, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    await _offer_slot(agent, convo)
    convo.caller_says("Zero five five ... nine eight seven ... six five four three.")
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "055 987 6543", "1990-05-17")
    convo.caller_says("it's oh five oh, double one two, three four five seven")
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501123457", "1990-05-17")


async def test_a_corrected_read_back_is_prepared_again_before_booking() -> None:
    # Phase 4 eval run: the caller corrected a digit, the model only *said* the new
    # number, the caller agreed, and the old number was booked.
    agent, transport, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.agent_says("Sara Ali, 050 123 4567. Shall I book it?")
    convo.caller_says("the number ends 4576, not 4567")
    convo.agent_says("Sorry: 050 123 4576. Shall I book it?")
    convo.caller_says("yes")
    with pytest.raises(ToolError, match="moved on"):
        await agent.confirm_pending_action(convo)
    assert [fn for fn, _ in transport.calls] == ["find_available_slots"]  # nothing written

    # A partial correction ("ends 4576") isn't a number the caller said, so the
    # provenance check makes the agent ask for the whole number once more.
    convo.agent_says("Could you say the whole number once more?")
    convo.caller_says("050 123 4576")
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234576", "1990-05-17")
    convo.agent_says("Sara Ali, 050 123 4576. Shall I book it?")
    convo.caller_says("yes")
    await agent.confirm_pending_action(convo)
    assert transport.calls[-1][1]["p_patient_phone"] == "+971501234576"


async def test_a_yes_split_across_two_messages_still_counts() -> None:
    agent, _, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.agent_says("Sara Ali, 050 123 4567. Shall I book it?")
    convo.caller_says("yes")
    convo.caller_says("that's all correct")
    assert json.loads(await agent.confirm_pending_action(convo))["result"] == "BOOKED"


async def test_a_named_weekday_must_match_the_date() -> None:
    # Phase 4 eval run: "Friday morning" was searched on a Sunday and offered as Friday.
    agent, transport, convo = _setup({"find_available_slots": SLOTS_ANSWER})
    with pytest.raises(ToolError, match=r"2026-12-13 is a Sunday, not a Friday\. The next Friday"):
        await agent.find_available_slots(convo, "SV-050", "2026-12-13", weekday="Friday")
    assert transport.calls == []
    await agent.find_available_slots(convo, "SV-050", "2026-12-11", weekday="Friday")
    assert len(transport.calls) == 1


async def test_the_read_back_must_say_the_number_that_will_be_stored() -> None:
    # Phase 4 runs: "five zero seven seven seven..." dropped the leading zero, and the
    # caller agreed to a number with a digit missing.
    agent, transport, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.agent_says("Sara Ali, mobile five zero one two three four five six seven. Book it?")
    convo.caller_says("yes")
    with pytest.raises(ToolError, match="050 123 4567, including the leading zero"):
        await agent.confirm_pending_action(convo)
    assert [fn for fn, _ in transport.calls] == ["find_available_slots"]

    # Said in words but complete, it counts: the caller heard every digit.
    agent, _, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "0501234567", "1990-05-17")
    convo.agent_says("Sara Ali, zero five zero, one two three, four five six seven. Book it?")
    convo.caller_says("yes")
    assert json.loads(await agent.confirm_pending_action(convo))["result"] == "BOOKED"


async def test_a_callback_number_must_come_from_the_call() -> None:
    # Wesam's first phone call: the agent said his number aloud but stored the example
    # number from its own prompt. Staff would have called a stranger.
    agent, transport, convo = _setup({"take_message": {"result": "OK", "ref": "T-1"}})
    convo.caller_says("can I speak to someone? call me on 054 245 1874")
    with pytest.raises(ToolError, match="has not said this callback number"):
        await agent.take_message(convo, "wants a person", "wants a person", "055 987 6543")
    assert transport.calls == []

    await agent.take_message(convo, "wants a person", "wants a person", "054 245 1874")
    assert transport.calls[-1][1]["p_callback_number"] == "+971542451874"


async def test_the_number_they_call_from_can_be_the_callback() -> None:
    agent, transport, convo = _setup({"take_message": {"result": "OK", "ref": "T-1"}})
    convo.userdata.caller_number = "+971542451874"  # from the phone line
    convo.caller_says("yes, call me back on this number")
    await agent.take_message(convo, "wants a person", "wants a person", "0542451874")
    assert transport.calls[-1][1]["p_callback_number"] == "+971542451874"


async def test_a_foreign_callback_number_said_by_the_caller_is_kept() -> None:
    agent, transport, convo = _setup({"take_message": {"result": "OK", "ref": "T-1"}})
    convo.caller_says("I'm abroad, my number is +44 7700 900123")
    await agent.take_message(convo, "wants a person", "wants a person", "+447700900123")
    assert transport.calls[-1][1]["p_callback_number"] == "+447700900123"


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("رقمي ٠٥٠ ١٢٣ ٤٥٦٧", "0501234567"),  # Arabic-Indic digits
        ("صفر خمسة صفر، واحد اثنين ثلاثة، أربعة خمسة ستة سبعة", "0501234567"),
        ("صفر خمسين واحد اثنين ثلاثة اربعه خمسه سته سبعه", "0501234567"),  # "zero fifty"
        ("صِفْر خمسة خمسة دبل واحد", "05511"),  # diacritics, "double"
        ("صفر خمسة وخمسة", "055"),  # "and five"
        ("oh five oh ١٢٣", "050123"),  # mixed
    ],
)
def test_arabic_digits_and_number_words(said: str, expected: str) -> None:
    from agent.receptionist import _digits_spoken

    assert _digits_spoken(said) == expected


async def test_an_arabic_caller_can_book_with_their_number() -> None:
    agent, transport, convo = _setup(
        {"find_available_slots": SLOTS_ANSWER, "book_appointment": {"result": "BOOKED"}}
    )
    await _offer_slot(agent, convo)
    convo.caller_says("رقم جوالي صفر خمسة صفر، واحد اثنين ثلاثة، أربعة خمسة ستة سبعة")
    out = json.loads(
        await agent.book_appointment(convo, SLOT["slot_id"], "سارة علي", "٠٥٠١٢٣٤٥٦٧", "1990-05-17")
    )
    assert out["read_back"]["mobile"] == "0501234567"
    # An Arabic read-back with Arabic digits still counts as having said the number.
    convo.agent_says("موعدك يوم الأربعاء، ورقم جوالك ٠٥٠ ١٢٣ ٤٥٦٧. صح؟")
    convo.caller_says("ايوه صح")
    await agent.confirm_pending_action(convo)
    assert transport.calls[-1][0] == "book_appointment"
    assert transport.calls[-1][1]["p_patient_phone"] == "+971501234567"


async def test_switching_to_arabic_changes_the_ears_and_the_voice() -> None:
    asked: list[str] = []
    ears, voice = object(), object()

    def models(language: str) -> Any:
        asked.append(language)
        return ears, voice

    agent = Receptionist(
        ClinicAPI(FakeTransport({}), "DXB-DC-0001"), "x", greet=False, language_models=models
    )
    convo = Conversation(CallState(call_id="call-1"))
    assert (await agent.switch_language(convo, "ar"))["status"] == "SWITCHED"
    assert convo.userdata.language == "ar"
    assert asked == ["ar"]
    assert agent.stt is ears and agent.tts is voice  # stored for the running pipeline
    assert (await agent.switch_language(convo, "ar"))["status"] == "ALREADY"
    assert asked == ["ar"]


async def test_a_text_only_session_switches_language_without_new_models() -> None:
    agent = Receptionist(
        ClinicAPI(FakeTransport({}), "DXB-DC-0001"),
        "x",
        greet=False,
        language_models=lambda _: None,
    )
    convo = Conversation(CallState(call_id="call-1"))
    await agent.switch_language(convo, "ar")
    assert convo.userdata.language == "ar"


async def test_a_line_without_arabic_says_so_and_stays_in_english() -> None:
    agent, _, convo = _setup({})
    with pytest.raises(ToolError, match="Arabic is not available"):
        await agent.switch_language(convo, "ar")
    assert convo.userdata.language == "en"


async def test_a_saved_message_alerts_staff_and_a_refused_one_does_not() -> None:
    class Spy:
        def __init__(self) -> None:
            self.alerts: list[Any] = []

        def send_soon(self, alert: Any) -> None:
            self.alerts.append(alert)

    spy = Spy()
    transport = FakeTransport({"take_message": {"result": "MESSAGE_RECORDED", "ticket": "T1"}})
    agent = Receptionist(
        ClinicAPI(transport, "DXB-DC-0001"),
        "x",
        greet=False,
        notifier=spy,
    )
    convo = Conversation(CallState(call_id="call-1"))
    convo.caller_says("call me on 054 245 1874, it's urgent, my face is swollen")
    await agent.take_message(convo, "swelling", "Swollen face", "0542451874", urgent=True)
    assert [(a.ticket, a.kind, a.callback_number) for a in spy.alerts] == [
        ("T1", "emergency", "+971542451874")
    ]
    assert convo.userdata.completed == ["message"]

    transport.answers["take_message"] = {"error": "INVALID_PHONE"}
    await agent.take_message(convo, "swelling", "Swollen face", "0542451874")
    assert len(spy.alerts) == 1  # nothing saved, nothing announced
    assert convo.userdata.completed == ["message"]


async def test_the_price_list_is_a_compact_table_by_category() -> None:
    service = {
        "code": "SV-052",
        "name": "Composite bonding",
        "category": "Cosmetic",
        "price_unit": "per tooth",
        "duration_min": 60,
        "price_min_aed": 900.0,
        "price_max_aed": 1400.0,
        "bookable_by_phone": False,
    }
    fixed = {**service, "code": "SV-050", "price_min_aed": 1800.0, "price_max_aed": 1800.0}
    agent, _, convo = _setup({"list_services": {"services": [service, fixed]}})
    out = json.loads(await agent.list_services(convo))
    assert out["columns"] == ["code", "name", "AED", "per", "minutes", "book_by_phone"]
    assert out["services"]["Cosmetic"] == [
        ["SV-052", "Composite bonding", "900-1400", "per tooth", 60, "no"],
        ["SV-050", "Composite bonding", "1800", "per tooth", 60, "no"],
    ]
    agent, _, convo = _setup({"list_services": {"error": "UNKNOWN_CATEGORY"}})
    assert json.loads(await agent.list_services(convo)) == {"error": "UNKNOWN_CATEGORY"}


async def test_the_daily_booking_limit_stops_further_tries_for_that_number() -> None:
    agent, transport, convo = _setup(
        {
            "find_available_slots": SLOTS_ANSWER,
            "book_appointment": {"error": "BOOKING_LIMIT", "hint": "from the database"},
        }
    )
    await _offer_slot(agent, convo)
    await agent.book_appointment(convo, SLOT["slot_id"], "Sara Ali", "050 123 4567", "1990-05-17")
    convo.agent_says("Sara Ali, 1 PM Wednesday, 050 123 4567. Shall I book it?")
    convo.caller_says("yes")
    out = json.loads(await agent.confirm_pending_action(convo))
    assert out["error"] == "BOOKING_LIMIT"
    assert "whatever the time" in out["hint"]  # the model must not try other times
    assert convo.userdata.pending is None
    with pytest.raises(ToolError, match="daily limit"):
        await agent.book_appointment(
            convo, SLOT["slot_id"], "Sara Ali", "050 123 4567", "1990-05-17"
        )
    assert [fn for fn, _ in transport.calls].count("book_appointment") == 1
