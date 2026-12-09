"""Smoke tests: the cheapest possible proof that the project is wired up.

If these fail, nothing else matters: a dependency is missing, a module has a
syntax error, or the package layout broke. They run in well under a second.
"""

from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "agent",
        "agent.config",
        "agent.main",
        "agent.chat",
        "agent.clinic_api",
        "agent.embeddings",
        "agent.llm",
        "agent.prompts",
        "agent.receptionist",
        "agent.speech",
        "agent.voice",
        "ingest.keyterms",
        "ingest.validation",
        "ingest.seed",
    ],
)
def test_modules_import(module: str) -> None:
    importlib.import_module(module)


def test_worker_has_an_entrypoint() -> None:
    from agent import main

    assert callable(main.entrypoint)
    assert callable(main.main)
