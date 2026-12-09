"""Turn the model's text into text that sounds right when spoken (design doc §5.5).

The prompt already asks the model to "write for the ear". This is the safety
net: a deterministic function that runs on every reply just before TTS. It is
code, not a prompt, so it is free, instant and unit-tested, and it never has a
bad day.

What it fixes:
  * "AED 450", "450 AED"      -> "450 dirhams"
  * "14:15", "09:00"          -> "2:15 PM", "9 AM"
  * "2026-12-10"              -> "Thursday 10 December"
  * "+971 50 123 4567"        -> digits read in small groups, with pauses
  * internal codes (SV-010, DR-01, slot ids) -> removed; callers never hear them
  * markdown (**, #, bullets) -> removed; it would be read out as symbols

Arabic calls (Phase 6) use the same rules with Arabic words: "450 درهم",
"4 العصر", "الأحد 14 ديسمبر", and Arabic-Indic digits written as 0-9, which the
Arabic voice reads correctly and our phone-number checks compare.

`SpeechBuffer` applies it to a *stream*: LLM text arrives in small chunks, and
"AED" may be in one chunk and "450" in the next. We hold text until a sentence
ends, so a pattern is never split. That costs a few milliseconds: Groq writes
a sentence faster than TTS could speak its first word.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterable, AsyncIterator
from datetime import date
from typing import Literal

Language = Literal["en", "ar"]

# --- numbers people hear --------------------------------------------------------

_PHONE = re.compile(
    r"(?<![\w-])(?:\+971|00971|0)[\s-]?(?:\d[\s-]?){8,9}(?![\w-])",
)
_MONEY_BEFORE = re.compile(r"\bAED\s?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)
_MONEY_AFTER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?AED\b", re.IGNORECASE)
_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?!\s?(?:am|pm|AM|PM|a\.m\.|p\.m\.))")
_ISO_DATE = re.compile(r"\b(20\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")

# --- things callers must never hear --------------------------------------------

_CODES = re.compile(r"\b(?:SV|DR)-\d+(?:_\d{8}T\d{4})?\b")
_MARKDOWN = re.compile(r"^\s*[-*•]\s+|\*+|__|`|^#+\s*", re.MULTILINE)
_SPACES = re.compile(r"[ \t]{2,}")
_EMPTY_PARENS = re.compile(r"\(\s*\)")


def _amount(raw: str) -> str:
    return raw.replace(",", "").removesuffix(".00")


def _money(m: re.Match[str]) -> str:
    return f"{_amount(m.group(1))} dirhams"


def _time(m: re.Match[str]) -> str:
    hour, minute = int(m.group(1)), int(m.group(2))
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12} {suffix}" if minute == 0 else f"{hour12}:{minute:02d} {suffix}"


def _date(m: re.Match[str]) -> str:
    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return f"{d:%A} {d.day} {d:%B}"


def _phone(m: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", m.group(0).replace("+", ""))
    if digits.startswith("00971"):
        digits = digits[2:]
    if digits.startswith("971"):
        head, rest = "plus 9 7 1", digits[3:]
    else:
        head, rest = "", digits
    # UAE mobile: 05X XXX XXXX (or 5X XXX XXXX after +971); landline: 04 XXX XXXX.
    if rest.startswith("0"):
        groups = (
            [rest[:3], rest[3:6], rest[6:]] if rest[1] == "5" else [rest[:2], rest[2:5], rest[5:]]
        )
    else:
        groups = (
            [rest[:2], rest[2:5], rest[5:]] if rest[0] == "5" else [rest[:1], rest[1:4], rest[4:]]
        )
    spoken = ", ".join(" ".join(g) for g in groups if g)
    return f"{head}, {spoken}" if head else spoken


# --- Arabic ---------------------------------------------------------------------

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_AR_WEEKDAYS = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
_AR_MONTHS = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
]  # fmt: skip
_AR_MONEY_AFTER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(?:AED|درهم|دراهم)", re.IGNORECASE)
_AR_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _money_ar(m: re.Match[str]) -> str:
    return f"{_amount(m.group(1))} درهم"


def _time_ar(m: re.Match[str]) -> str:
    """Gulf-style time of day: '16:30' -> '4:30 العصر', '09:00' -> '9 الصبح'."""
    hour, minute = int(m.group(1)), int(m.group(2))
    part = "الصبح" if hour < 12 else "الظهر" if hour < 14 else "العصر" if hour < 18 else "المسا"
    hour12 = hour % 12 or 12
    clock = str(hour12) if minute == 0 else f"{hour12}:{minute:02d}"
    return f"{clock} {part}"


def _date_ar(m: re.Match[str]) -> str:
    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return f"{_AR_WEEKDAYS[d.weekday()]} {d.day} {_AR_MONTHS[d.month - 1]}"


def _phone_ar(m: re.Match[str]) -> str:
    # Same grouping as English, joined with the Arabic comma.
    return _phone(m).replace("plus", "+").replace(", ", "، ")


def _for_speech_ar(text: str) -> str:
    text = text.translate(_AR_DIGITS)
    text = _PHONE.sub(_phone_ar, text)
    text = _MONEY_BEFORE.sub(_money_ar, text)
    text = _AR_MONEY_AFTER.sub(_money_ar, text)
    text = _ISO_DATE.sub(_date_ar, text)
    return _AR_TIME.sub(_time_ar, text)


def for_speech(text: str, language: Language = "en") -> str:
    """Rewrite one piece of reply text so TTS says it the way a person would."""
    text = _MARKDOWN.sub("", text)
    text = _CODES.sub("", text)
    text = _EMPTY_PARENS.sub("", text)
    if language == "ar":
        text = _for_speech_ar(text)
    else:
        text = _PHONE.sub(_phone, text)
        text = _MONEY_BEFORE.sub(_money, text)
        text = _MONEY_AFTER.sub(_money, text)
        text = _ISO_DATE.sub(_date, text)
        text = _TIME.sub(_time, text)
        text = text.replace("&", " and ")
    text = _SPACES.sub(" ", text)
    return re.sub(r"\s+([,.?!،؟])", r"\1", text)


# --- streaming ------------------------------------------------------------------

# A sentence ends at . ? ! or a newline, followed by whitespace. "Dr. Haddad"
# would split early, which is harmless: none of our patterns contain "Dr. ".
_SENTENCE_END = re.compile(r"(?<=[.?!؟\n])\s+")  # ؟ is the Arabic question mark


class SpeechBuffer:
    """Holds streamed text until a sentence is complete, then releases it rewritten."""

    def __init__(self, language: Language = "en") -> None:
        self._pending = ""
        self._language: Language = language

    def push(self, chunk: str) -> str:
        self._pending += chunk
        parts = _SENTENCE_END.split(self._pending)
        if len(parts) == 1:
            return ""
        self._pending = parts[-1]
        return for_speech(" ".join(parts[:-1]), self._language) + " "

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return for_speech(rest, self._language) if rest.strip() else ""


async def speakable(text: AsyncIterable[str], language: Language = "en") -> AsyncIterator[str]:
    """Apply `for_speech` to a stream of LLM text, sentence by sentence."""
    buffer = SpeechBuffer(language)
    async for chunk in text:
        if ready := buffer.push(chunk):
            yield ready
    if rest := buffer.flush():
        yield rest
