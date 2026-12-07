from __future__ import annotations

from pathlib import Path

import pytest

from agent.config import Environment, Settings

ROOT = Path(__file__).resolve().parents[1]


def _env_example_keys() -> set[str]:
    keys = set()
    for line in (ROOT / ".env.example").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            keys.add(line.split("=", 1)[0])
    return keys


def test_env_example_matches_settings() -> None:
    """Every setting is documented, and every documented variable is used."""
    fields = {name.upper() for name in Settings.model_fields}
    assert _env_example_keys() == fields


def test_defaults_need_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _env_example_keys():
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None)
    assert s.environment is Environment.DEV
    assert s.missing("deepgram_api_key", "groq_model") == ["DEEPGRAM_API_KEY"]


def test_secrets_never_print(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret")
    s = Settings(_env_file=None)
    assert "gsk_super_secret" not in repr(s)
    assert "gsk_super_secret" not in str(s.groq_api_key)
