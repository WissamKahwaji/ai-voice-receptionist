from __future__ import annotations

import re

import pytest

from agent import prompts
from agent.receptionist import prompt_values

CONTEXT = {
    "clinic_name": "Pearl Coast Dental Clinic",
    "weekday": "Tuesday",
    "today": "2026-12-08",
    "now": "2026-12-08 12:20",
    "open_now": True,
    "today_hours": [{"open": "09:00", "close": "21:00"}],
}


def test_renders_every_placeholder() -> None:
    text = prompts.render(prompt_values(CONTEXT, "+971501234567"))
    assert "Today is Tuesday 2026-12-08" in text
    assert "09:00 to 21:00" in text
    assert not re.search(r"\$[a-z_]+", text), "unfilled placeholder"


def test_missing_value_fails_loudly() -> None:
    values = prompt_values(CONTEXT, None)
    del values["today"]
    with pytest.raises(KeyError, match="today"):
        prompts.render(values)


def test_unknown_when_the_api_is_down() -> None:
    """Without the API we still know the date, but must not claim the clinic is open."""
    values = prompt_values(None, None)
    assert values["open_now"] == "unknown"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", values["today"])


def test_prompt_fits_its_token_budget() -> None:
    """Design doc §7.2: under ~1,500 tokens. It is re-sent on every turn, and on Groq's
    free tier (8K tokens/minute) every token is rate-limit budget. ~4 chars per token."""
    text = prompts.render(prompt_values(CONTEXT, None))
    assert len(text) / 4 < 1500
