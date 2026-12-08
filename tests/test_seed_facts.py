"""The flagship's exact facts (clinic_facts) are built from the KB files correctly."""

from __future__ import annotations

from ingest.seed import DEFAULT_DATA_DIR, clinic_facts, read_kb


def test_every_topic_is_built_from_the_kb() -> None:
    facts = clinic_facts(read_kb(DEFAULT_DATA_DIR))
    assert set(facts) == {
        "location", "contact", "hours", "insurance", "payment", "price_policy",
        "cancellation_policy", "booking_requirements", "emergency", "facilities",
        "languages", "privacy", "complaints",
    }  # fmt: skip
    assert "Al Wasl Road" in facts["location"]["address"]
    assert "24 hours" in facts["cancellation_policy"]["policy"]
    assert facts["emergency"]["after_hours_line"].startswith("+971")
