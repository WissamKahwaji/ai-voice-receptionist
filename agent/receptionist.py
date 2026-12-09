"""The receptionist: one LiveKit Agent, its per-call state, and its tools.

The line this file defends (design doc §4.2, and LiveKit's own guidance):
the MODEL interprets the conversation and proposes actions; CODE owns state,
permissions and effects. Concretely:

  * The patient token from verify_caller lives in CallState and is never shown
    to the model, so no prompt injection can make the model use someone else's.
  * The model can only book a slot that find_available_slots offered in this
    call, and the slot decides the service. Nothing it invents gets through.
  * Writes happen in two steps. book/reschedule/cancel only *prepare* an action
    and return the details to read back. confirm_pending_action performs it, and
    refuses unless the caller has said something since it was prepared. The
    model decides whether that reply was a "yes" (meaning is its job); code
    guarantees there WAS a reply after the read-back (ordering is ours).
  * The idempotency key for a booking is made here, once per prepared action,
    never by the model.

Tools return compact JSON facts, not sentences: the model chooses the words.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterable, AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from livekit import rtc
from livekit.agents import (
    Agent,
    AgentSession,
    ModelSettings,
    RunContext,
    ToolError,
    function_tool,
    stt,
    tts,
)

from agent import prompts
from agent.clinic_api import ClinicAPI, ClinicAPIError, ClinicAPIUnavailable
from agent.embeddings import Embedder, EmbeddingError
from agent.notify import StaffAlert, StaffNotifier
from agent.speech import Language, speakable

logger = logging.getLogger("receptionist")

InfoTopic = Literal[
    "hours",
    "location",
    "contact",
    "insurance",
    "payment",
    "cancellation_policy",
    "booking_requirements",
    "emergency",
    "dentists",
    "facilities",
    "languages",
    "privacy",
    "complaints",
]
TimeOfDay = Literal["morning", "afternoon", "evening"]
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
Weekday = Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

UNAVAILABLE = (
    "The clinic system is unavailable right now. Apologise, do not guess or claim "
    "anything was done, and offer to take a message for the team."
)


# --------------------------------------------------------------------------- state


@dataclass
class PendingAction:
    """A write the caller has heard but not yet agreed to."""

    kind: Literal["book", "reschedule", "cancel"]
    params: dict[str, Any]
    read_back: dict[str, Any]
    # The caller's latest message when this was prepared. Confirmation needs a newer one.
    prepared_after_message: str | None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class CallState:
    """Everything this call knows, owned by code. One per session (AgentSession.userdata)."""

    call_id: str | None = None
    caller_number: str | None = None
    clinic_name: str = "the clinic"
    # Secret: proves identity to the API. Never put it in a tool result.
    patient_token: str | None = field(default=None, repr=False)
    patient_first_names: list[str] = field(default_factory=list)
    offered_slots: dict[str, dict[str, Any]] = field(default_factory=dict)  # slot_id -> slot
    appointments: dict[str, dict[str, Any]] = field(default_factory=dict)  # "A1" -> appointment
    pending: PendingAction | None = None
    # What this call achieved, appended by code when the API confirms it. The
    # call's outcome is derived from this, never judged by the model.
    completed: list[str] = field(default_factory=list)
    # The read-back of each write the API confirmed: what a simulation grades
    # the call on (did it book the slot the caller chose?).
    receipts: list[dict[str, Any]] = field(default_factory=list)
    # Seconds from the caller finishing to the agent's voice starting, per reply.
    reply_latencies: list[float] = field(default_factory=list)
    # The language the call is in: what speech recognition listens for and which voice
    # speaks. Changed only by switch_language, so code always knows (Phase 6).
    language: Language = "en"
    # This caller ID already made 5 calls in the last hour: say so and hang up.
    over_limit: bool = False
    # Mobile numbers the database refused for a new booking today (2 a day each).
    booking_limited: set[str] = field(default_factory=set)


_DONE = {"book": "booked", "reschedule": "rescheduled", "cancel": "cancelled"}
_OUTCOME_ORDER = ("booked", "rescheduled", "cancelled", "handoff", "message")


def call_outcome(state: CallState, caller_turns: int) -> str:
    """How the call ended, for the calls table. The most consequential thing that
    happened wins: a call that booked and also left a message counts as booked."""
    for outcome in _OUTCOME_ORDER:
        if outcome in state.completed:
            return outcome
    if caller_turns == 0 or state.pending is not None:
        return "abandoned"  # never spoke, or hung up before agreeing to a read-back
    return "faq"


# --------------------------------------------------------------------------- helpers


def _json(data: Any) -> str:
    """Compact JSON for the model. Dropping nulls saves tokens on every turn."""

    def strip(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if x is not None}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v

    return json.dumps(strip(data), ensure_ascii=False, separators=(",", ":"))


_PREPARE = {
    "book": "book_appointment",
    "reschedule": "reschedule_appointment",
    "cancel": "cancel_appointment",
}


def _awaiting(pending: PendingAction) -> str:
    # Simulated callers heard "I have booked..." at the read-back: say plainly it isn't.
    return _json(
        {
            "status": "AWAITING_CONFIRMATION",
            "next": "Not done yet. Read this back and ask if it is right.",
            "read_back": pending.read_back,
        }
    )


BOOKING_LIMIT_HINT = (
    "Nothing was booked. This mobile number already has 2 new bookings today, which is "
    "the daily limit for one number, whatever the time. Don't try other times. Tell the "
    "caller plainly and offer to take a message so the team can help."
)


def _price_table(res: dict[str, Any]) -> dict[str, Any]:
    """The price list as a table: column names once, not once per service.

    The list stays in the conversation for the rest of the call, so its size is
    paid on every later reply (Phase 6, D8: 4,800 characters became about 2,300).
    Prices read "900-1400" for a range and "1800" for a fixed price.
    """
    if "services" not in res:
        return res  # an error: pass it through

    def aed(low: float, high: float) -> str:
        low_s, high_s = f"{low:g}", f"{high:g}"
        return low_s if low_s == high_s else f"{low_s}-{high_s}"

    by_category: dict[str, list[list[Any]]] = {}
    for sv in res["services"]:
        by_category.setdefault(sv["category"], []).append(
            [
                sv["code"],
                sv["name"],
                aed(sv["price_min_aed"], sv["price_max_aed"]),
                sv["price_unit"],
                sv["duration_min"],
                "yes" if sv["bookable_by_phone"] else "no",
            ]
        )
    return {
        "columns": ["code", "name", "AED", "per", "minutes", "book_by_phone"],
        "services": by_category,
    }


def _parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ToolError(f"{name} must be a calendar date as YYYY-MM-DD, got {value!r}.") from None


_UAE_PHONE = re.compile(r"^(?:00971|971|0)(\d{8,9})$")


def _uae_phone(value: str) -> str:
    """The number as the clinic stores it (+971...), or a ToolError the model can act on.

    Mirrors internal.normalize_uae_phone in the database, so a number that passes here is
    never rejected at confirm time, after the caller has already agreed to the read-back.
    Speech recognition drops digits when a caller pauses mid-number, so this check runs
    while the caller is still giving details.
    """
    digits = re.sub(r"[^0-9]", "", ascii_digits(value or ""))
    match = _UAE_PHONE.match(digits)
    if match is None:
        raise ToolError(
            f"{value!r} is not a complete UAE number ({len(digits)} digits heard). A UAE mobile "
            "is 10 digits starting 05, like 050 123 4567. Read back the digits you heard and ask "
            "the caller to say the whole number again."
        )
    return "+971" + match.group(1)


def _callback_number(session: AgentSession[Any], state: CallState, value: str) -> str:
    """The callback number, only if it came from this call: the caller said it, or it's
    the number they are calling from. On Wesam's first phone call the model stored the
    example number from its own prompt while saying the right one aloud, so staff would
    have called a stranger. Provenance is checked by code, like the booking's mobile."""
    digits = re.sub(r"[^0-9]", "", ascii_digits(value or ""))
    if state.caller_number and digits and state.caller_number.endswith(digits[-9:]):
        return state.caller_number
    try:
        uae: str | None = _uae_phone(value)
    except ToolError:
        uae = None  # maybe a foreign number: check its digits as given
    if uae is not None and _caller_said(session, uae):
        return uae
    if uae is None and len(digits) >= 7 and digits in _all_caller_digits(session):
        return "+" + digits if value.strip().startswith("+") else digits
    raise ToolError(
        "The caller has not said this callback number in this call. Ask for the number "
        "(or offer the number they are calling from, if known) and use exactly what they say."
    )


def _all_caller_digits(session: AgentSession[Any]) -> str:
    return "".join(
        _digits_spoken(item.text_content or "")
        for item in session.history.items
        if item.type == "message" and item.role == "user"
    )


def _caller_said(session: AgentSession[Any], phone: str) -> bool:
    """Did these digits come from the caller? Joined across messages, because a pause
    mid-number splits it into two turns. A provenance check, not intent: the model
    still decides what the caller meant."""
    said = "".join(
        _digits_spoken(item.text_content or "")
        for item in session.history.items
        if item.type == "message" and item.role == "user"
    )
    return phone.removeprefix("+971") in said


_DIGIT_WORDS = {
    w: str(n)
    for n, words in enumerate(
        [
            ("zero", "oh", "o"),
            ("one",),
            ("two",),
            ("three",),
            ("four",),
            ("five",),
            ("six",),
            ("seven",),
            ("eight",),
            ("nine",),
        ]
    )
    for w in words
}


# Gulf callers say numbers in Arabic, and transcripts or the model may write them with
# Arabic-Indic digits (٠٥٠). Spellings are normalized first (see _normalize_arabic), so
# one form per word is enough. Tens ("خمسين", fifty) are kept because "zero fifty" is a
# common way to say 050.
_DIGIT_WORDS.update(
    {
        w: str(n)
        for n, words in enumerate(
            [
                ("صفر",),
                ("واحد", "وحده"),
                ("اثنين", "اثنان", "ثنين", "اتنين"),
                ("ثلاثه", "ثلاث", "تلاته", "تلات"),
                ("اربعه", "اربع"),
                ("خمسه", "خمس"),
                ("سته", "ست"),
                ("سبعه", "سبع"),
                ("ثمانيه", "ثمان", "ثماني", "تمانيه"),
                ("تسعه", "تسع"),
            ]
        )
        for w in words
    }
)
_DIGIT_WORDS.update(
    {
        "عشره": "10",
        "عشرين": "20",
        "ثلاثين": "30",
        "اربعين": "40",
        "خمسين": "50",
        "ستين": "60",
        "سبعين": "70",
        "ثمانين": "80",
        "تسعين": "90",
    }
)
_REPEATS = {"double": 2, "triple": 3, "دبل": 2}
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ARABIC_DIACRITICS = re.compile("[\u064b-\u0652\u0640]")  # harakat and tatweel


def ascii_digits(text: str) -> str:
    """'٠٥٠ ١٢٣' -> '050 123': Arabic-Indic digits as the database stores them."""
    return text.translate(_ARABIC_DIGITS)


def _normalize_arabic(word: str) -> str:
    word = _ARABIC_DIACRITICS.sub("", word)
    return word.translate(str.maketrans("أإآىة", "ااايه"))


def _digits_spoken(text: str) -> str:
    """'oh five five, double one 2' -> '05511'+'2': the digits in a message, said or typed.

    Arabic works the same way: 'صفر خمسين، واحد ٢' -> '050'+'1'+'2'. A leading 'و'
    ("and") is dropped when what follows is a number word ('وخمسه' -> '5').
    """
    out: list[str] = []
    repeat = 1
    tokens = re.findall(r"[0-9]|[a-z]+|[\u0621-\u0652]+", ascii_digits(text).lower())
    for raw in tokens:
        word = _normalize_arabic(raw) if raw[0] >= "\u0621" else raw
        if word in _REPEATS:
            repeat = _REPEATS[word]
            continue
        digit = word if word.isdigit() else _DIGIT_WORDS.get(word)
        if digit is None and word.startswith("و"):
            digit = _DIGIT_WORDS.get(word[1:])
        if digit is not None:
            out.append(digit * repeat)
        repeat = 1
    return "".join(out)


def _heard_read_back(session: AgentSession[Any], pending: PendingAction) -> bool:
    """True if, after the action was prepared, the agent finished speaking (not cut off)
    and the caller spoke after that. Only then can their reply be an answer to it."""
    items = [i for i in session.history.items if i.type == "message"]
    start = next((n + 1 for n, i in enumerate(items) if i.id == pending.prepared_after_message), 0)
    spoke = False
    for item in items[start:]:
        if item.role == "assistant" and not item.interrupted:
            spoke = True
        elif item.role == "user" and spoke:
            return True
    return False


def _read_back_said_number(session: AgentSession[Any], pending: PendingAction) -> bool:
    """For a booking: did the agent's read-back contain the mobile number we will store,
    digit for digit, leading zero included? In the Phase 4 runs the model read
    0507771243 as "five zero seven seven seven..." and the caller agreed to a number
    with a digit missing. What the caller heard must be what gets written."""
    mobile = pending.read_back.get("mobile") if pending.kind == "book" else None
    if not mobile:
        return True
    items = [i for i in session.history.items if i.type == "message"]
    start = next((n + 1 for n, i in enumerate(items) if i.id == pending.prepared_after_message), 0)
    return any(
        mobile in _digits_spoken(item.text_content or "")
        for item in items[start:]
        if item.role == "assistant" and not item.interrupted
    )


def _talked_past_read_back(session: AgentSession[Any], pending: PendingAction) -> bool:
    """True if the agent spoke again after the caller's first reply to the read-back.

    The yes that counts is the caller's answer to the read-back of exactly this
    version. In the first Phase 4 eval run the caller corrected one digit, the
    model only *said* the corrected number, the caller agreed, and the old number
    was booked. When the exchange goes past one reply, the details are prepared
    again from the tool, so what gets written is what was read back last.
    A reply split across two caller messages still counts as one."""
    items = [i for i in session.history.items if i.type == "message"]
    start = next((n + 1 for n, i in enumerate(items) if i.id == pending.prepared_after_message), 0)
    stage = "read_back"  # -> "replied" -> agent spoke again
    for item in items[start:]:
        if stage == "read_back" and item.role == "assistant" and not item.interrupted:
            stage = "spoke"
        elif stage == "spoke" and item.role == "user":
            stage = "replied"
        elif stage == "replied" and item.role == "assistant":
            return True
    return False


def _local(phone: str) -> str:
    """+971501234567 -> 0501234567: how a UAE caller expects to hear their number."""
    return "0" + phone.removeprefix("+971")


def _latest_user_message_id(session: AgentSession[Any]) -> str | None:
    for item in reversed(session.history.items):
        if item.type == "message" and item.role == "user":
            return item.id
    return None


def _slot_summary(slot: dict[str, Any]) -> dict[str, Any]:
    return {k: slot.get(k) for k in ("weekday", "date", "time", "dentist")}


async def _api(coro: Any) -> dict[str, Any]:
    """Await a Clinic API call, turning failures into an instruction the model can follow."""
    try:
        result: dict[str, Any] = await coro
        return result
    except ClinicAPIUnavailable:
        raise ToolError(UNAVAILABLE) from None
    except ClinicAPIError as exc:
        logger.error("clinic api rejected a request: %s", exc)  # our bug: make it visible
        raise ToolError(UNAVAILABLE) from None


# --------------------------------------------------------------------------- prompt


def dubai_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Dubai"))


def prompt_values(context: dict[str, Any] | None, caller_number: str | None) -> dict[str, str]:
    """Values for the prompt's "Right now" section.

    `context` comes from get_call_context. If the API was unreachable at call
    start we still know the date (from our own clock) but NOT whether the clinic
    is open, and we say "unknown" rather than guess.
    """
    if context is None:
        now = dubai_now()
        return {
            "clinic_name": "the clinic",
            "weekday": now.strftime("%A"),
            "today": now.date().isoformat(),
            "time": now.strftime("%H:%M"),
            "open_now": "unknown",
            "today_hours": "unknown",
            "caller_number": caller_number or "unknown",
        }
    spans = context.get("today_hours") or []
    return {
        "clinic_name": context["clinic_name"],
        "weekday": context["weekday"],
        "today": context["today"],
        "time": context["now"][-5:],
        "open_now": "yes" if context["open_now"] else "no",
        "today_hours": ", ".join(f"{s['open']} to {s['close']}" for s in spans) or "closed today",
        "caller_number": caller_number or "unknown",
    }


# --------------------------------------------------------------------------- agent


def greeting(state: CallState) -> str:
    """The first thing every caller hears. Fixed text, spoken by code (design §14):

    * the AI disclosure is guaranteed, word for word, instead of "usually" (a prompt);
    * it costs no LLM request, so the caller hears it as soon as the call connects;
    * it's added to the chat history, so the model knows it has been said.
    """
    return (
        f"Hello, thank you for calling {state.clinic_name}. "
        "You're speaking with the clinic's AI assistant, and this call may be recorded "
        "to help us improve. How can I help you today?"
    )


# "For Arabic, just speak Arabic." Said after the English greeting.
ARABIC_INVITE = "وإذا تفضّل العربي، تكلّم بالعربي."


async def _spoken(voice: tts.TTS[Any], text: str) -> AsyncIterator[rtc.AudioFrame]:
    async with voice.synthesize(text) as stream:
        async for chunk in stream:
            yield chunk.frame


class Receptionist(Agent):
    def __init__(
        self,
        api: ClinicAPI,
        instructions: str,
        *,
        greet: bool = True,
        embedder: Embedder | None = None,
        extra_tools: list[Any] | None = None,
        language_models: Callable[[Language], tuple[stt.STT[Any], tts.TTS[Any]] | None]
        | None = None,
        notifier: StaffNotifier | None = None,
    ) -> None:
        # extra_tools: tools that exist only when configured (transfer_to_staff).
        super().__init__(instructions=instructions, tools=extra_tools or [])
        self._clinic = api
        self._greet = greet
        self._embedder = embedder  # None: the knowledge base is searched by keywords only
        self._language_models = language_models  # None: English only on this line
        self._notifier = notifier  # None: messages are saved but nobody is emailed
        self._built: dict[Language, tuple[stt.STT[Any], tts.TTS[Any]] | None] = {}

    async def on_enter(self) -> None:
        if self._greet:
            state: CallState = self.session.userdata
            # Not interruptible: the disclosure must be heard in full.
            self.session.say(greeting(state), allow_interruptions=False)
            if self._language_models is not None:
                # One Arabic line in the Arabic voice, so an Arabic caller knows they
                # can just speak Arabic. Pre-rendered audio: the English voice can't say it.
                arabic = self._models("ar")
                if arabic is None:  # text-only session: the words are enough
                    self.session.say(ARABIC_INVITE)
                else:
                    self.session.say(ARABIC_INVITE, audio=_spoken(arabic[1], ARABIC_INVITE))

    def _models(self, language: Language) -> tuple[stt.STT[Any], tts.TTS[Any]] | None:
        """Each language's ears and voice are built once per call and reused."""
        if language not in self._built:
            assert self._language_models is not None  # noqa: S101 (callers check)
            self._built[language] = self._language_models(language)
        return self._built[language]

    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[rtc.AudioFrame]:
        """Every reply passes through `speakable` on its way to the voice (agent/speech.py)."""
        language: Language = self.session.userdata.language
        async for frame in Agent.default.tts_node(self, speakable(text, language), model_settings):
            yield frame

    # ---- language ----------------------------------------------------------

    @function_tool
    async def switch_language(
        self, context: RunContext[CallState], language: Literal["en", "ar"]
    ) -> dict[str, Any]:
        """Switch the call to Arabic ("ar") or English ("en"): the language you listen for
        and the voice you speak with. Call it as soon as the caller speaks Arabic or asks
        for Arabic. While in English, a caller message that is English-looking nonsense
        may be Arabic misheard: ask once, briefly, in both languages. Switch back to
        English only if the caller asks. Afterwards, reply only in the new language."""
        state = context.userdata
        if language == state.language:
            return {"status": "ALREADY", "language": language}
        if self._language_models is None:
            raise ToolError(
                "Arabic is not available on this line. Apologise briefly in English, "
                "continue in English, and offer to take a message for an Arabic-speaking "
                "team member."
            )
        models = self._models(language)
        if models is not None:  # None in a text-only session: there is nothing to hear
            listen, voice = models
            self.update_options(stt=listen, tts=voice)
        state.language = language
        logger.info("language switched", extra={"call_id": state.call_id, "language": language})
        return {"status": "SWITCHED", "language": language}

    # ---- facts -------------------------------------------------------------

    @function_tool
    async def get_clinic_info(self, context: RunContext[CallState], topic: InfoTopic) -> str:
        """Get exact clinic facts. Prices are NOT here: use list_services for any price.

        Args:
            topic: hours (opening times, holidays); location (address, parking, directions,
                accessibility); contact; insurance (which insurers, direct billing); payment;
                cancellation_policy (fees, late arrival); booking_requirements (what to bring,
                children); emergency; dentists (names, specialties, gender, languages, days);
                facilities; languages; privacy; complaints.
        """
        return _json(await _api(self._clinic.get_clinic_info(topic)))

    @function_tool
    async def list_services(self, context: RunContext[CallState]) -> str:
        """The price list: every service with its price range in AED, duration, and whether it
        can be booked by phone. Call it before saying any price, and quote only its numbers.
        Also use it to pick the right service code to book."""
        # No category filter: the whole table is small, and simulated callers showed
        # the model guessing categories ("check-up") that don't exist, costing a retry.
        return _json(_price_table(await _api(self._clinic.list_services())))

    @function_tool
    async def search_knowledge_base(self, context: RunContext[CallState], question: str) -> str:
        """Search the clinic's documents for questions the other tools don't answer: care
        after a treatment (filling, extraction, whitening, implant), children, sedation and
        anxious patients, what a treatment involves, a dentist's background, a knocked-out
        tooth, late arrival, records and complaints. Answer only from the passages returned.
        Never use it for prices, opening hours, insurers or free times: the other tools have
        those, exactly.

        Args:
            question: The caller's question in English as one full, plain sentence, for
                example "Can I eat straight after a filling?". Translate an Arabic question:
                the clinic's documents are in English (60 passages, 5 in Arabic).
        """
        started = time.perf_counter()
        embedding = None
        if self._embedder is not None:
            try:
                embedding = await self._embedder.embed_query(question)
            except EmbeddingError as exc:
                # A slow or failing embedding service must not leave the caller in
                # silence: keyword search alone still finds most answers.
                logger.warning("kb embedding failed, searching by keywords only: %s", exc)
        res = await _api(self._clinic.search_knowledge_base(question, embedding))
        logger.info(
            "kb search",
            extra={
                "mode": res.get("search"),
                "ms": round((time.perf_counter() - started) * 1000),
                "sources": [r["source_id"] for r in res.get("results", [])],
            },
        )
        # The model gets the passages and their ids; scores are for logs and evals.
        passages = [
            {"source": r["source_id"], "title": r["title"], "text": r["text"]}
            for r in res.get("results", [])
        ]
        return _json({"passages": passages})

    # ---- availability and booking -----------------------------------------

    @function_tool
    async def find_available_slots(
        self,
        context: RunContext[CallState],
        service_code: str,
        date_from: str,
        date_to: str | None = None,
        dentist_id: str | None = None,
        time_of_day: TimeOfDay | None = None,
        weekday: Weekday | None = None,
    ) -> str:
        """Find free appointment times for a service. Returns up to five options.

        Args:
            service_code: The service's code from list_services, for example SV-001.
            date_from: First day to search, YYYY-MM-DD.
            date_to: Last day to search, YYYY-MM-DD. Omit to search one day only.
            dentist_id: Only if the caller asked for a specific dentist (id from get_clinic_info).
            time_of_day: Only if the caller has a preference.
            weekday: If the caller named a day of the week, that day: the tool checks
                that date_from falls on it.
        """
        start = _parse_date(date_from, "date_from")
        if weekday is not None and start.strftime("%A") != weekday:
            # Calendar arithmetic is code's job: in the first Phase 4 eval run the
            # model searched a Sunday for "Friday" and offered its times as Friday's.
            today = dubai_now().date()
            ahead = (WEEKDAYS.index(weekday) - today.weekday()) % 7
            raise ToolError(
                f"{start.isoformat()} is a {start.strftime('%A')}, not a {weekday}. "
                f"The next {weekday} is {(today + timedelta(days=ahead)).isoformat()}."
            )
        end = _parse_date(date_to, "date_to") if date_to else None
        res = await _api(
            self._clinic.find_available_slots(service_code, start, end, dentist_id, time_of_day)
        )
        code = res.get("service", {}).get("code")
        for slot in res.get("slots", []):
            context.userdata.offered_slots[slot["slot_id"]] = {**slot, "service_code": code}
        return _json(res)

    @function_tool
    async def book_appointment(
        self,
        context: RunContext[CallState],
        slot_id: str,
        patient_full_name: str,
        mobile_number: str,
        date_of_birth: str,
    ) -> str:
        """Prepare a booking and get the details to read back. This does NOT book yet: read the
        details to the caller, and call confirm_pending_action only after they agree.

        Args:
            slot_id: A slot_id returned by find_available_slots in this call.
            patient_full_name: The patient's full name (the person being treated).
            mobile_number: A UAE contact number for the booking.
            date_of_birth: The patient's date of birth, YYYY-MM-DD.
        """
        state = context.userdata
        slot = state.offered_slots.get(slot_id.strip())
        if slot is None:
            raise ToolError("Unknown slot_id. Only use a slot_id returned by find_available_slots.")
        phone = _uae_phone(mobile_number)
        if not _caller_said(context.session, phone):
            raise ToolError(
                "The caller has not said this number in this call. Ask them for their mobile "
                "number; never fill one in."
            )
        if phone in state.booking_limited:
            raise ToolError(BOOKING_LIMIT_HINT)
        dob = _parse_date(date_of_birth, "date_of_birth")
        state.pending = PendingAction(
            kind="book",
            params={
                "slot_id": slot["slot_id"],
                "service_code": slot["service_code"],
                "patient_name": patient_full_name,
                "patient_phone": phone,
                "date_of_birth": dob,
            },
            read_back={
                **_slot_summary(slot),
                "patient": patient_full_name,
                "mobile": _local(phone),
                "date_of_birth": dob.isoformat(),
            },
            prepared_after_message=_latest_user_message_id(context.session),
        )
        return _awaiting(state.pending)

    @function_tool
    async def confirm_pending_action(self, context: RunContext[CallState]) -> str:
        """Carry out the booking, reschedule or cancellation you just read back. Call this only
        when the caller's latest reply agrees to exactly those details."""
        state = context.userdata
        pending = state.pending
        if pending is None:
            raise ToolError("Nothing is waiting for confirmation. Prepare the action first.")
        if _latest_user_message_id(context.session) == pending.prepared_after_message:
            raise ToolError(
                "Nothing is done yet: the caller has not answered since the details were "
                "prepared. Read the details back, wait for their reply, and if they agree call "
                "confirm_pending_action again. Never say it is done before it succeeds."
            )
        if not _heard_read_back(context.session, pending):
            raise ToolError(
                "The caller has not heard the details yet: your read-back was not spoken in "
                "full. Read them back now and wait for their answer."
            )
        if not _read_back_said_number(context.session, pending):
            mobile = pending.read_back["mobile"]
            raise ToolError(
                "Nothing is done yet: your read-back did not say the mobile number exactly. "
                f"Read the details back again, writing the number as digits: {mobile[:3]} "
                f"{mobile[3:6]} {mobile[6:]}, including the leading zero. Then wait for the reply."
            )
        if _talked_past_read_back(context.session, pending):
            raise ToolError(
                "Nothing is done yet. The conversation moved on after the read-back, so its "
                f"answer may not be about these details. Call {_PREPARE[pending.kind]} again "
                "with the details as they are now, including any the caller corrected, read "
                "the new details back and wait. Don't call confirm_pending_action until then."
            )

        if pending.kind == "book":
            res = await _api(
                self._clinic.book_appointment(
                    **pending.params,
                    idempotency_key=f"{state.call_id or 'nocall'}:{pending.id}",
                    call_id=state.call_id,
                )
            )
        elif pending.kind == "cancel":
            res = await _api(self._clinic.cancel_appointment(self._token(state), **pending.params))
        else:
            res = await _api(
                self._clinic.reschedule_appointment(self._token(state), **pending.params)
            )

        for slot in res.get("alternatives", []):
            code = pending.params.get("service_code") or state.offered_slots.get(
                pending.params.get("new_slot_id", ""), {}
            ).get("service_code")
            state.offered_slots[slot["slot_id"]] = {**slot, "service_code": code}
        if res.get("error") == "BOOKING_LIMIT":
            # About the number, not the time: no other time will work today.
            state.pending = None
            state.booking_limited.add(pending.params["patient_phone"])
            return _json({"error": "BOOKING_LIMIT", "hint": BOOKING_LIMIT_HINT})
        if "error" not in res:
            state.pending = None  # done; a second confirm must not repeat it
            state.completed.append(_DONE[pending.kind])
            state.receipts.append({"kind": _DONE[pending.kind], **pending.read_back})
        # The model never needs the uuid; the caller never hears it.
        res.pop("appointment_id", None)
        return _json(res)

    # ---- identity and existing appointments --------------------------------

    def _token(self, state: CallState) -> str:
        if state.patient_token is None:
            raise ToolError("The caller is not verified yet. Call verify_caller first.")
        return state.patient_token

    @function_tool
    async def verify_caller(
        self, context: RunContext[CallState], phone_number: str, date_of_birth: str
    ) -> str:
        """Verify the caller's identity before any existing appointment is revealed or changed.

        Args:
            phone_number: The phone number the appointment was booked with.
            date_of_birth: The patient's date of birth, YYYY-MM-DD.
        """
        res = await _api(
            self._clinic.verify_caller(phone_number, _parse_date(date_of_birth, "date_of_birth"))
        )
        state = context.userdata
        if res.get("verified"):
            state.patient_token = res.pop("patient_token")
            state.patient_first_names = res.get("first_names", [])
            state.appointments.clear()
        return _json(res)

    @function_tool
    async def list_my_appointments(self, context: RunContext[CallState]) -> str:
        """List the verified caller's upcoming appointments, each with a short reference."""
        state = context.userdata
        res = await _api(self._clinic.lookup_appointments(self._token(state)))
        if "error" in res:
            return _json(res)
        state.appointments = {f"A{i}": a for i, a in enumerate(res["appointments"], start=1)}
        return _json(
            {
                "appointments": [
                    {"ref": ref, **{k: v for k, v in a.items() if k != "appointment_id"}}
                    for ref, a in state.appointments.items()
                ]
            }
        )

    def _appointment(self, state: CallState, ref: str) -> dict[str, Any]:
        appt = state.appointments.get(ref.strip().upper())
        if appt is None:
            raise ToolError("Unknown appointment ref. Call list_my_appointments first.")
        return appt

    @function_tool
    async def reschedule_appointment(
        self, context: RunContext[CallState], appointment_ref: str, new_slot_id: str
    ) -> str:
        """Prepare moving an appointment to a new time. Read the change back (and any late-change
        fee) and call confirm_pending_action only after the caller agrees.

        Args:
            appointment_ref: The ref from list_my_appointments, for example A1.
            new_slot_id: A slot_id from find_available_slots for the same service.
        """
        state = context.userdata
        self._token(state)
        appt = self._appointment(state, appointment_ref)
        slot = state.offered_slots.get(new_slot_id.strip())
        if slot is None:
            raise ToolError("Unknown slot_id. Only use a slot_id returned by find_available_slots.")
        if slot["service_code"] != appt["service_code"]:
            raise ToolError(
                f"That slot is for a different service. Search slots for {appt['service_code']}."
            )
        state.pending = PendingAction(
            kind="reschedule",
            params={"appointment_id": appt["appointment_id"], "new_slot_id": slot["slot_id"]},
            read_back={
                "from": _slot_summary(appt),
                "to": _slot_summary(slot),
                "service": appt["service"],
                "late_change_fee_aed": appt.get("late_change_fee_aed"),
            },
            prepared_after_message=_latest_user_message_id(context.session),
        )
        return _awaiting(state.pending)

    @function_tool
    async def cancel_appointment(self, context: RunContext[CallState], appointment_ref: str) -> str:
        """Prepare cancelling an appointment. Read it back (and any late-change fee) and call
        confirm_pending_action only after the caller agrees.

        Args:
            appointment_ref: The ref from list_my_appointments, for example A1.
        """
        state = context.userdata
        self._token(state)
        appt = self._appointment(state, appointment_ref)
        state.pending = PendingAction(
            kind="cancel",
            params={"appointment_id": appt["appointment_id"]},
            read_back={
                **_slot_summary(appt),
                "service": appt["service"],
                "late_change_fee_aed": appt.get("late_change_fee_aed"),
            },
            prepared_after_message=_latest_user_message_id(context.session),
        )
        return _awaiting(state.pending)

    # ---- people ------------------------------------------------------------

    @function_tool
    async def take_message(
        self,
        context: RunContext[CallState],
        reason: str,
        summary: str,
        callback_number: str,
        urgent: bool = False,
    ) -> str:
        """Leave a message for clinic staff to call the caller back. Use it when the caller wants
        a person, you cannot answer, a tool keeps failing, or for any emergency.

        Args:
            reason: A few words, for example "insurance question".
            summary: What the caller needs, in full, so staff need not ask again.
            callback_number: The number staff should call back.
            urgent: True for emergencies and severe pain.
        """
        callback = _callback_number(context.session, context.userdata, callback_number)
        res = await _api(
            self._clinic.take_message(
                kind="emergency" if urgent else "message",
                reason=reason,
                summary=summary,
                callback_number=callback,
                call_id=context.userdata.call_id,
            )
        )
        if not res.get("ticket"):
            return _json(res)  # e.g. INVALID_PHONE: nothing was saved, nothing to announce
        context.userdata.completed.append("message")
        if self._notifier is not None:
            self._notifier.send_soon(
                StaffAlert(
                    ticket=str(res["ticket"]),
                    kind="emergency" if urgent else "message",
                    reason=reason,
                    summary=summary,
                    callback_number=callback,
                    clinic_name=context.userdata.clinic_name,
                    created_at=datetime.now(ZoneInfo("Asia/Dubai")),
                )
            )
        return _json(res)


# --------------------------------------------------------------------------- wiring


async def start_call(
    api: ClinicAPI,
    *,
    channel: str,
    caller_number: str | None = None,
    room: str | None = None,
    caller_hash: str | None = None,
) -> tuple[CallState, str]:
    """Create the per-call state and the rendered instructions.

    If the Clinic API is down at call start, the call still starts (with an
    "unknown" open status and no call record): a receptionist that answers and
    takes a message beats one that doesn't pick up.
    """
    state = CallState(caller_number=caller_number)
    context: dict[str, Any] | None = None
    try:
        context = await api.get_call_context()
        state.clinic_name = context["clinic_name"]
        # The call record gets the hash, never the number (agent/telephony.py).
        state.call_id, state.over_limit = await api.start_call(channel, caller_hash, room)
    except ClinicAPIError as exc:
        logger.error("call starting without clinic context: %s", exc)
    instructions = prompts.render(prompt_values(context, caller_number))
    logger.info(
        "call ready",
        extra={"call_id": state.call_id, "prompt_version": prompts.RECEPTIONIST_VERSION},
    )
    return state, instructions
