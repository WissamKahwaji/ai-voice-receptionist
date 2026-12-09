"""Retrieval eval: does the knowledge-base search find the right passage?

    make eval-retrieval        (needs `make testdb`; embeds each question once, then caches)

It measures *finding*, apart from *answering*. When the receptionist gives a
wrong answer, this tells you whether the search failed (fix chunking,
embeddings, ranking) or the model did (fix the prompt). No LLM involved.

Three ways to search, on the same questions:
  keywords   full-text only (what the call falls back to if embeddings fail)
  meaning    vector similarity only
  hybrid     both, merged with Reciprocal Rank Fusion (what the agent uses)

Metrics:
  hit@3  share of questions with an expected passage in the top 3 (the agent
         sees 3). The Phase 3 target is 90%.
  MRR    mean reciprocal rank: 1 if the right passage is first, 1/2 if second,
         1/3 if third, 0 if absent. Rewards putting it first.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from agent.clinic_api import ClinicAPI
from agent.config import get_settings
from agent.embeddings import Embedder
from agent.sql_transport import SqlTransport

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = ROOT / ".cache" / "query_embeddings.json"
DEFAULT_DB = "postgresql://postgres:postgres@localhost:54329/app"
TARGET = 0.90


async def _embeddings(questions: list[str], model: str) -> dict[str, list[float]]:
    cache: dict[str, list[float]] = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    missing = [q for q in questions if f"{model}|{q}" not in cache]
    if missing:
        key = get_settings().google_api_key
        if key is None:
            raise SystemExit("ERROR: GOOGLE_API_KEY is needed to embed new questions.")
        embedder = Embedder(key.get_secret_value(), model, timeout_s=10)
        try:
            for q in missing:
                cache[f"{model}|{q}"] = await embedder.embed_query(q)
        finally:
            await embedder.aclose()
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache))
    return {q: cache[f"{model}|{q}"] for q in questions}


def _rank(results: list[dict[str, Any]], expect: list[str]) -> int | None:
    ids = [r["source_id"] for r in results]
    return next((i + 1 for i, sid in enumerate(ids) if sid in expect), None)


async def run(db_url: str, verbose: bool) -> float:
    spec = json.loads((HERE / "questions.json").read_text())
    questions = spec["questions"]
    model = get_settings().embedding_model
    vectors = await _embeddings([q["q"] for q in questions], model)
    api = ClinicAPI(SqlTransport(db_url), spec["clinic"])

    modes = ("keywords", "meaning", "hybrid")
    scores: dict[str, list[float]] = {m: [] for m in modes}
    unanswerable: list[tuple[str, float]] = []
    for item in questions:
        q, expect = item["q"], item["expect"]
        runs = {
            "keywords": await api.search_knowledge_base(q, None),
            "meaning": await api.search_knowledge_base("", vectors[q]),
            "hybrid": await api.search_knowledge_base(q, vectors[q]),
        }
        if not expect:
            top = runs["meaning"]["results"]
            unanswerable.append((q, top[0]["similarity"] if top else 0.0))
            continue
        line = []
        for m in modes:
            rank = _rank(runs[m]["results"], expect)
            scores[m].append(1 / rank if rank else 0.0)
            line.append(f"{m[0]}:{rank or '-'}")
        got = [r["source_id"] for r in runs["hybrid"]["results"]]
        miss = _rank(runs["hybrid"]["results"], expect) is None
        if verbose or miss:
            print(f"{'MISS' if miss else '    '} {' '.join(line):<16} {q}")
            if miss:
                print(f"       expected {expect}, hybrid gave {got}")

    n = len(scores["hybrid"])
    print(f"\n{n} questions with an answer in the documents")
    print(f"{'search':<10} {'hit@3':>6} {'MRR':>6}")
    for m in modes:
        hits = sum(1 for s in scores[m] if s > 0) / n
        mrr = sum(scores[m]) / n
        print(f"{m:<10} {hits:>6.0%} {mrr:>6.2f}")
    print("\nNo answer in the documents (best meaning-similarity found):")
    for q, sim in unanswerable:
        print(f"  {sim:.3f}  {q}")
    hybrid_hit = sum(1 for s in scores["hybrid"] if s > 0) / n
    print(f"\nhybrid hit@3 {hybrid_hit:.0%} (target {TARGET:.0%})")
    return hybrid_hit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--verbose", "-v", action="store_true", help="show every question")
    args = parser.parse_args()
    db_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_DB)
    return 0 if asyncio.run(run(db_url, args.verbose)) >= TARGET else 1


if __name__ == "__main__":
    sys.exit(main())
