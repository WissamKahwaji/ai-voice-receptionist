"""Text-for-speech: what the caller hears (no network, no model)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from agent.speech import SpeechBuffer, for_speech, speakable


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        # money
        ("A check-up is AED 450.", "A check-up is 450 dirhams."),
        ("It costs 1,800 AED in total.", "It costs 1800 dirhams in total."),
        ("Between AED 300 and AED 600.", "Between 300 dirhams and 600 dirhams."),
        ("That is 450.00 AED.", "That is 450 dirhams."),
        # times
        ("I have 14:15 free.", "I have 2:15 PM free."),
        ("We open at 09:00.", "We open at 9 AM."),
        ("Hours are 09:00-17:00.", "Hours are 9 AM-5 PM."),
        ("At 12:30 or 00:15.", "At 12:30 PM or 12:15 AM."),
        ("Already spoken: 2:15 pm.", "Already spoken: 2:15 pm."),
        # dates
        ("How about 2026-12-10?", "How about Thursday 10 December?"),
        # phone numbers
        ("Is it 0501234567?", "Is it 0 5 0, 1 2 3, 4 5 6 7?"),
        ("Call +971 50 123 4567.", "Call plus 9 7 1, 5 0, 1 2 3, 4 5 6 7."),
        ("Our line is +971 4 555 0142.", "Our line is plus 9 7 1, 4, 5 5 5, 0 1 4 2."),
        ("Or 04 555 0142.", "Or 0 4, 5 5 5, 0 1 4 2."),
        ("Try 00971501234567.", "Try plus 9 7 1, 5 0, 1 2 3, 4 5 6 7."),
        # codes the caller must never hear
        ("The cleaning (SV-010) is 45 minutes.", "The cleaning is 45 minutes."),
        ("With DR-01 at that time.", "With at that time."),
        ("Slot DR-01_20261209T1300 is free.", "Slot is free."),
        # markdown and symbols
        ("**Thursday** at 10 AM", "Thursday at 10 AM"),
        ("- Thursday\n- Friday", "Thursday\nFriday"),
        ("Scaling & polishing", "Scaling and polishing"),
        # left alone
        ("Is 4 PM okay?", "Is 4 PM okay?"),
        ("We have 5 dentists and 3 rooms.", "We have 5 dentists and 3 rooms."),
        ("Price includes 5% VAT.", "Price includes 5% VAT."),
    ],
)
def test_for_speech(written: str, spoken: str) -> None:
    assert for_speech(written) == spoken


def test_buffer_never_splits_a_pattern_across_chunks() -> None:
    buffer = SpeechBuffer()
    out = [buffer.push(c) for c in ["A clean", "ing is AE", "D 4", "50. Shall I", " book it?"]]
    out.append(buffer.flush())
    assert "".join(out) == "A cleaning is 450 dirhams. Shall I book it?"
    assert out[:3] == ["", "", ""]  # nothing is spoken before the sentence is complete


async def _chunks(*parts: str) -> AsyncIterator[str]:
    for p in parts:
        yield p


async def test_speakable_stream() -> None:
    spoken = [s async for s in speakable(_chunks("Your number is 050", "1234567. ", "Right?"))]
    assert spoken == ["Your number is 0 5 0, 1 2 3, 4 5 6 7. ", "Right?"]


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("السعر 450 AED", "السعر 450 درهم"),
        ("السعر AED 1,200", "السعر 1200 درهم"),
        ("موعدك 2026-12-13 الساعة 16:00", "موعدك الأحد 13 ديسمبر الساعة 4 العصر"),
        ("الساعة 09:30", "الساعة 9:30 الصبح"),
        ("رقمك ٠٥٠ ١٢٣ ٤٥٦٧ ، صح؟", "رقمك 0 5 0، 1 2 3، 4 5 6 7، صح؟"),
        ("**تمام** SV-010 اليوم", "تمام اليوم"),
    ],
)
def test_for_speech_arabic(written: str, spoken: str) -> None:
    assert for_speech(written, "ar") == spoken


def test_an_arabic_question_mark_ends_a_sentence() -> None:
    buffer = SpeechBuffer("ar")
    assert buffer.push("السعر 450 AED؟ ") == "السعر 450 درهم؟ "
