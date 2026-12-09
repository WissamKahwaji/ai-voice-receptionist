"""Load the knowledge base into Postgres: pick passages, embed them, upsert.

    uv run python -m ingest.kb --dry-run    # show what would be stored; no network, no database
    uv run python -m ingest.kb              # embed what changed + load into SUPABASE_DB_URL

What goes in (design doc §8.1, ADR-009, ADR-016): the dataset's ready-made
passages (data/knowledge_base/kb_chunks.jsonl), minus every fact that has one
correct value and already lives in a table behind a tool:
  * opening hours and the insurer list   -> get_clinic_info
  * prices                               -> list_services (except add-ons it
                                            doesn't list: their passage is the only copy)
  * dentists' working days               -> find_available_slots
Whole passages about those are skipped; inside the others, the sentences that
state them are removed. Two copies of a price drift apart one day, and the
caller hears the wrong one.

Design choices worth noticing:
  * Idempotent and incremental: chunks are keyed by (clinic, source_id), and
    each stores a hash of exactly what was embedded and with which model. A
    re-run embeds only new or edited passages and deletes ones that left the
    dataset. Edit one FAQ, pay for one embedding.
  * A local cache (.cache/kb_embeddings.json, git-ignored) remembers every
    embedding by that hash, so recreating the test database or loading the
    same text into Supabase costs no API calls at all.
  * One transaction: the knowledge base is never half updated.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.embeddings import DIMENSIONS, Embedder, to_pgvector

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "knowledge_base" / "kb_chunks.jsonl"
CACHE = ROOT / ".cache" / "kb_embeddings.json"
DEFAULT_MODEL = "gemini-embedding-001"

SKIP_DOC_TYPES = {"hours", "insurance"}  # get_clinic_info has them, exactly
SKIP_FAQ_SECTIONS = {"hours", "pricing"}  # get_clinic_info, list_services
SKIP_IDS = {"CH-FAQ-006", "CH-FAQ-023"}  # "Do you accept my insurance?" (en, ar): the insurer list
PRICE = re.compile(r"\bAED\b|درهم")
SERVICE_FACTS = re.compile(r"\bAED\b|^Duration:")  # list_services has both, exactly
SENTENCE_END = re.compile(r"(?<=[.!?؟])\s+")


@dataclass(frozen=True)
class Passage:
    clinic: str  # external id, 'DXB-DC-0001'
    source_id: str
    doc_type: str
    language: str
    title: str
    text: str

    def content_hash(self, model: str) -> str:
        raw = f"{model}|{DIMENSIONS}|{self.title}|{self.text}"
        return hashlib.sha256(raw.encode()).hexdigest()


def _drop_sentences(text: str, unwanted: re.Pattern[str]) -> str:
    """Remove the sentences that match. 'Dr. Omar' splits too, which is harmless:
    both halves are kept or both are price-free, and they're re-joined with a space."""
    lines = []
    for line in text.split("\n"):
        kept = [s for s in SENTENCE_END.split(line) if not unwanted.search(s)]
        lines.append(" ".join(kept).strip())
    return "\n".join(line for line in lines if line)


def _title(row: dict[str, Any]) -> str:
    text: str = row["text"]
    if row["doc_type"] == "faq":
        return text.split("\n", 1)[0].removeprefix("Q:").strip()
    if row["doc_type"] == "doctor":
        return text.split(",", 1)[0]
    if row["doc_type"] == "service":
        return text.split(" at ", 1)[0]
    if " (" in text[:80]:
        return text.split(" (", 1)[0]
    return str(row["section"]).replace("_", " ").capitalize()


def passage(row: dict[str, Any], priced: frozenset[str] = frozenset()) -> Passage | None:
    """One dataset row -> what we store, or None when it belongs to a tool.
    `priced`: the service codes list_services carries (their prices come from there)."""
    doc_type, section, text = row["doc_type"], row["section"], row["text"]
    if row["chunk_id"] in SKIP_IDS or doc_type in SKIP_DOC_TYPES:
        return None
    if doc_type == "faq" and section in SKIP_FAQ_SECTIONS:
        return None
    if doc_type == "faq":
        question, answer = text.split("\n", 1)
        answer = _drop_sentences(answer.removeprefix("A:").strip(), PRICE)
        if not answer:
            return None  # the whole answer was a price
        text = f"{question}\nA: {answer}"
    if doc_type == "service":
        if row["metadata"].get("service_id") in priced:
            text = _drop_sentences(text, SERVICE_FACTS)
        else:
            # Not on the price list (an add-on with no bookable duration, such as
            # IV sedation): this passage is the only copy of its price, so the
            # price stays. The meaningless "about 0 minutes" goes.
            text = _drop_sentences(text, re.compile(r"^Duration:"))
    if doc_type == "doctor":
        text = _drop_sentences(text, re.compile(r"^Working days and hours:"))
    return Passage(
        clinic=row["metadata"]["clinic_id"],
        source_id=row["chunk_id"],
        doc_type=doc_type,
        language=row["language"],
        title=_title(row),
        text=text,
    )


def read_passages(path: Path = CHUNKS) -> tuple[list[Passage], int]:
    from ingest.seed import DEFAULT_DATA_DIR, validate_all

    _, kb = validate_all(DEFAULT_DATA_DIR)  # the same services the seed loads
    priced = frozenset(s["service_id"] for s in kb["valid_services"])
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    passages = [p for p in (passage(r, priced) for r in rows) if p is not None]
    return passages, len(rows) - len(passages)


def _load_cache() -> dict[str, list[float]]:
    if CACHE.exists():
        cache: dict[str, list[float]] = json.loads(CACHE.read_text())
        return cache
    return {}


async def embed_missing(
    passages: list[Passage], model: str, embedder: Embedder | None
) -> tuple[dict[str, list[float]], int]:
    """Vectors for every passage, by content hash: from the cache, else the API."""
    cache = _load_cache()
    missing = [p for p in passages if p.content_hash(model) not in cache]
    if missing:
        if embedder is None:
            raise SystemExit("ERROR: GOOGLE_API_KEY is needed to embed new passages.")
        vectors = await embedder.embed_documents([(p.title, p.text) for p in missing])
        for p, v in zip(missing, vectors, strict=True):
            cache[p.content_hash(model)] = v
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache))
    return cache, len(missing)


def load(db_url: str, passages: list[Passage], vectors: dict[str, list[float]], model: str) -> str:
    import psycopg

    with psycopg.connect(db_url) as conn, conn.transaction():
        changed = deleted = 0
        for clinic in sorted({p.clinic for p in passages}):
            row = conn.execute(
                "select id from public.clinics where external_id = %s", (clinic,)
            ).fetchone()
            if row is None:
                raise SystemExit(f"ERROR: clinic {clinic} is not in the database (run the seed).")
            clinic_uuid = row[0]
            mine = [p for p in passages if p.clinic == clinic]
            stored: dict[str, str] = dict(
                conn.execute(
                    "select source_id, content_hash from public.kb_chunks where clinic_id = %s",
                    (clinic_uuid,),
                ).fetchall()
            )
            for p in mine:
                digest = p.content_hash(model)
                if stored.get(p.source_id) == digest:
                    continue
                doc_id = _document(conn, clinic_uuid, p)
                conn.execute(
                    """
                    insert into public.kb_chunks
                      (document_id, clinic_id, source_id, doc_type, language, heading, content,
                       embedding, content_hash, updated_at)
                    values (%s, %s, %s, %s, %s, %s, %s, %s::extensions.vector, %s, now())
                    on conflict (clinic_id, source_id) do update set
                      document_id = excluded.document_id, doc_type = excluded.doc_type,
                      language = excluded.language, heading = excluded.heading,
                      content = excluded.content, embedding = excluded.embedding,
                      content_hash = excluded.content_hash, updated_at = now()
                    """,
                    (
                        doc_id,
                        clinic_uuid,
                        p.source_id,
                        p.doc_type,
                        p.language,
                        p.title,
                        p.text,
                        to_pgvector(vectors[digest]),
                        digest,
                    ),
                )
                changed += 1
            gone = sorted(set(stored) - {p.source_id for p in mine})
            if gone:
                conn.execute(
                    "delete from public.kb_chunks where clinic_id = %s and source_id = any(%s)",
                    (clinic_uuid, gone),
                )
                deleted += len(gone)
    return f"{changed} passages written, {len(passages) - changed} unchanged, {deleted} removed"


def _document(conn: Any, clinic_uuid: Any, p: Passage) -> Any:
    """One kb_documents row per clinic, kind of document and language."""
    row = conn.execute(
        "select id from public.kb_documents where clinic_id = %s and title = %s and language = %s",
        (clinic_uuid, p.doc_type, p.language),
    ).fetchone()
    if row:
        return row[0]
    return conn.execute(
        "insert into public.kb_documents (clinic_id, title, source_path, language) "
        "values (%s, %s, %s, %s) returning id",
        (clinic_uuid, p.doc_type, str(CHUNKS.relative_to(ROOT)), p.language),
    ).fetchone()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="list passages; no network or DB")
    args = parser.parse_args(argv)

    passages, skipped = read_passages()
    print(f"Passages: {len(passages)} to store, {skipped} left to the tools")
    if args.dry_run:
        for p in passages:
            print(f"  {p.source_id:<18} {p.language} {p.doc_type:<11} {p.title[:60]}")
        print("Dry run: nothing written.")
        return 0

    from agent.config import get_settings

    settings = get_settings()
    if settings.supabase_db_url is None:
        print("ERROR: SUPABASE_DB_URL is not set (see docs/SETUP.md).", file=sys.stderr)
        return 1
    key = settings.google_api_key
    embedder = (
        Embedder(key.get_secret_value(), settings.embedding_model, timeout_s=60) if key else None
    )
    model = settings.embedding_model

    async def embed() -> tuple[dict[str, list[float]], int]:
        try:
            return await embed_missing(passages, model, embedder)
        finally:
            if embedder:
                await embedder.aclose()

    vectors, embedded = asyncio.run(embed())
    print(f"Embeddings: {embedded} from the API, {len(passages) - embedded} from the cache")
    print(load(settings.supabase_db_url.get_secret_value(), passages, vectors, model))
    return 0


if __name__ == "__main__":
    sys.exit(main())
