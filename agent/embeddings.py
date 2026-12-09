"""Text embeddings from Gemini (design doc §8, ADR-016): 768 numbers per text.

An embedding places a text in a space where texts that mean similar things
sit close together, so "numb mouth after treatment" lands near the passage
"After a filling: wait until the numbness wears off". The knowledge-base
search compares the caller's question with every passage this way.

Two task types, on purpose. Gemini embeds a stored passage (RETRIEVAL_DOCUMENT)
and a question (RETRIEVAL_QUERY) slightly differently, so a short question
lands near the longer passage that answers it rather than near other
questions. Mixing them up quietly lowers the hit rate.

768 dimensions, not the model's full 3072: a quarter of the storage and a
faster search, for a small loss of quality (Google's published scores for 768
are close to the full size's). The database column is vector(768), so changing this
means a migration and a re-ingest.

Failure policy: on a call, the embedding has a 1 s budget. A timeout or an
error raises EmbeddingError, and the caller searches by keywords alone.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from typing import Any

import httpx

from agent.config import Settings

logger = logging.getLogger("receptionist.embeddings")

DIMENSIONS = 768
API = "https://generativelanguage.googleapis.com/v1beta/"
QUERY_TIMEOUT_S = 1.0
BATCH_SIZE = 100  # the API's limit per batchEmbedContents request


class EmbeddingError(Exception):
    """The embedding service could not answer in time."""


class Embedder:
    def __init__(
        self,
        api_key: str,
        model: str = "gemini-embedding-001",
        *,
        timeout_s: float = QUERY_TIMEOUT_S,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self._http = http or httpx.AsyncClient(
            base_url=API, headers={"x-goog-api-key": api_key}, timeout=timeout_s
        )
        # Callers ask the same few questions; a hit skips the network entirely.
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    async def embed_query(self, text: str) -> list[float]:
        key = " ".join(text.lower().split())
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        body = {
            "content": {"parts": [{"text": text}]},
            "taskType": "RETRIEVAL_QUERY",
            "outputDimensionality": DIMENSIONS,
        }
        data = await self._post(f"models/{self.model}:embedContent", body)
        vector = _vector(data["embedding"])
        self._cache[key] = vector
        if len(self._cache) > 256:
            self._cache.popitem(last=False)
        return vector

    async def embed_documents(self, docs: list[tuple[str, str]]) -> list[list[float]]:
        """Embed (title, text) passages for storage. The title helps the model place the text."""
        vectors: list[list[float]] = []
        for start in range(0, len(docs), BATCH_SIZE):
            requests = [
                {
                    "model": f"models/{self.model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": "RETRIEVAL_DOCUMENT",
                    "title": title,
                    "outputDimensionality": DIMENSIONS,
                }
                for title, text in docs[start : start + BATCH_SIZE]
            ]
            data = await self._post(
                f"models/{self.model}:batchEmbedContents", {"requests": requests}
            )
            vectors.extend(_vector(e) for e in data["embeddings"])
        return vectors

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self._http.post(path, json=body)
        except httpx.TransportError as exc:  # timeouts, DNS, refused connections
            raise EmbeddingError(repr(exc)) from None
        if resp.status_code != 200:
            # The body can echo the request, never the key (it's in a header).
            raise EmbeddingError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        result: dict[str, Any] = resp.json()
        return result

    async def aclose(self) -> None:
        await self._http.aclose()


def _vector(embedding: dict[str, Any]) -> list[float]:
    values = [float(v) for v in embedding["values"]]
    if len(values) != DIMENSIONS:
        raise EmbeddingError(f"expected {DIMENSIONS} numbers, got {len(values)}")
    return values


def build_embedder(settings: Settings) -> Embedder | None:
    """None without a Google key: the agent then searches by keywords only."""
    if settings.google_api_key is None:
        logger.warning("GOOGLE_API_KEY not set: knowledge-base search uses keywords only")
        return None
    return Embedder(settings.google_api_key.get_secret_value(), settings.embedding_model)


def to_pgvector(values: list[float]) -> str:
    """pgvector's text form, '[0.1,0.2,...]'. It is also a JSON array, so the
    same string works over PostgREST and over a direct connection."""
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"
