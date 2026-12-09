from __future__ import annotations

import json

from ingest.keyterms import MAX_TERMS, OUT, build_keyterms
from ingest.seed import DEFAULT_DATA_DIR, read_kb


def test_committed_keyterms_match_the_knowledge_base() -> None:
    """If this fails: run `uv run python -m ingest.keyterms` and commit the result."""
    kb = read_kb(DEFAULT_DATA_DIR)
    clinic_id = kb["clinic"]["clinic"]["clinic_id"]
    assert json.loads(OUT.read_text()) == {clinic_id: build_keyterms(kb)}


def test_keyterms_are_the_hard_words() -> None:
    terms = build_keyterms(read_kb(DEFAULT_DATA_DIR))
    assert len(terms) <= MAX_TERMS
    assert len(terms) == len(set(terms))
    for expected in ("Daman", "Layla Haddad", "Jumeirah 2", "Clear aligners"):
        assert expected in terms
    assert not any(t.startswith("Dr. ") or "(" in t for t in terms)
