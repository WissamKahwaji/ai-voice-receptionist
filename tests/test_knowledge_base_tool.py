"""search_knowledge_base, the tool: no LLM, no network, no database.

What code guarantees here, whatever the model does: a failing embedding
service degrades to keyword search instead of silence or an error, and the
model receives only passages (no scores or internals to talk about).
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from livekit.agents import ToolError

from agent.clinic_api import ClinicAPI, ClinicAPIUnavailable
from agent.embeddings import DIMENSIONS, Embedder, EmbeddingError
from agent.receptionist import CallState, Receptionist
from tests.test_receptionist_tools import Conversation, FakeTransport

FOUND = {
    "search": "hybrid",
    "results": [
        {
            "source_id": "CH-AFTERCARE-02",
            "title": "After a filling",
            "text": "Wait until the numbness wears off before eating.",
            "similarity": 0.72,
            "matched_by": ["meaning", "keywords"],
        }
    ],
}


class FakeEmbedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked: list[str] = []

    async def embed_query(self, text: str) -> list[float]:
        self.asked.append(text)
        if self.fail:
            raise EmbeddingError("timeout")
        return [0.5] * DIMENSIONS


def _agent(answer: Any, embedder: Any) -> tuple[Receptionist, FakeTransport, Conversation]:
    transport = FakeTransport({"search_knowledge_base": answer})
    agent = Receptionist(
        ClinicAPI(transport, "DXB-DC-0001"), "instructions", greet=False, embedder=embedder
    )
    return agent, transport, Conversation(CallState(call_id="call-1"))


async def test_the_question_is_searched_by_meaning_and_keywords() -> None:
    embedder = FakeEmbedder()
    agent, transport, convo = _agent(FOUND, embedder)
    out = json.loads(await agent.search_knowledge_base(convo, "Can I eat after a filling?"))
    assert embedder.asked == ["Can I eat after a filling?"]
    ((fn, params),) = transport.calls
    assert fn == "search_knowledge_base"
    assert params["p_query"] == "Can I eat after a filling?"
    assert params["p_embedding"].startswith("[0.5,0.5,")
    # Passages and their ids only: the model has no scores to mention.
    assert out == {
        "passages": [
            {
                "source": "CH-AFTERCARE-02",
                "title": "After a filling",
                "text": "Wait until the numbness wears off before eating.",
            }
        ]
    }


async def test_a_failing_embedding_falls_back_to_keywords() -> None:
    agent, transport, convo = _agent(
        {"search": "keywords_only", "results": []}, FakeEmbedder(fail=True)
    )
    out = json.loads(await agent.search_knowledge_base(convo, "parking?"))
    assert transport.calls[0][1]["p_embedding"] is None
    assert out == {"passages": []}


async def test_no_embedder_means_keywords_only() -> None:
    agent, transport, convo = _agent(FOUND, None)
    await agent.search_knowledge_base(convo, "parking?")
    assert transport.calls[0][1]["p_embedding"] is None


async def test_a_database_outage_is_said_not_guessed() -> None:
    agent, _, convo = _agent(ClinicAPIUnavailable("down"), FakeEmbedder())
    with pytest.raises(ToolError, match="unavailable"):
        await agent.search_knowledge_base(convo, "parking?")


# ---- the Gemini client, over a fake HTTP server ------------------------------


def _embedder(handler: Any) -> Embedder:
    http = httpx.AsyncClient(
        base_url="https://example.test/v1beta/", transport=httpx.MockTransport(handler)
    )
    return Embedder("k", "gemini-embedding-001", http=http)


async def test_a_question_is_embedded_once_then_cached() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        assert request.url.path == "/v1beta/models/gemini-embedding-001:embedContent"
        return httpx.Response(200, json={"embedding": {"values": [0.1] * DIMENSIONS}})

    e = _embedder(handler)
    assert len(await e.embed_query("Parking?")) == DIMENSIONS
    await e.embed_query("  parking? ")  # same question, different spacing and case
    assert len(seen) == 1
    assert seen[0]["taskType"] == "RETRIEVAL_QUERY"
    assert seen[0]["outputDimensionality"] == DIMENSIONS


async def test_passages_are_embedded_as_documents_in_batches() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path.endswith(":batchEmbedContents")
        assert {r["taskType"] for r in body["requests"]} == {"RETRIEVAL_DOCUMENT"}
        return httpx.Response(
            200, json={"embeddings": [{"values": [0.2] * DIMENSIONS}] * len(body["requests"])}
        )

    vectors = await _embedder(handler).embed_documents([("t", "x")] * 150)  # 2 requests
    assert len(vectors) == 150


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429, text="quota"),
        httpx.Response(200, json={"embedding": {"values": [0.1] * 3}}),  # wrong size
    ],
)
async def test_errors_become_embedding_errors(response: httpx.Response) -> None:
    e = _embedder(lambda _: response)
    with pytest.raises(EmbeddingError):
        await e.embed_query("q")


async def test_a_timeout_becomes_an_embedding_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(EmbeddingError):
        await _embedder(handler).embed_query("q")
