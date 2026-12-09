"""search_knowledge_base against real Postgres + pgvector, with hand-made vectors.

No embedding API here: each test passage gets a vector we chose, so we know
exactly which one is "closest" and the test checks the SQL, not a model.
The passages go to a clinic that has no knowledge base of its own, inside the
test's rolled-back transaction.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from agent.embeddings import DIMENSIONS, to_pgvector
from tests.db.helpers import CLINIC, call

pytestmark = pytest.mark.db


def _axis(i: int, j: int | None = None) -> list[float]:
    """A unit vector along axis i, or halfway between axes i and j."""
    v = [0.0] * DIMENSIONS
    v[i] = 1.0
    if j is not None:
        v[j] = 1.0
    return v


@pytest.fixture
def other_clinic(conn: psycopg.Connection[Any]) -> str:
    row = conn.execute(
        "select external_id from public.clinics c where external_id <> %s and not exists "
        "(select 1 from public.kb_chunks k where k.clinic_id = c.id) order by 1 limit 1",
        (CLINIC,),
    ).fetchone()
    assert row is not None
    return str(row[0])


def _add(
    conn: psycopg.Connection[Any],
    clinic: str,
    source_id: str,
    text: str,
    vector: list[float],
    language: str = "en",
) -> None:
    conn.execute(
        """
        with c as (select id from public.clinics where external_id = %(clinic)s),
        d as (insert into public.kb_documents (clinic_id, title)
              select id, 'test' from c returning id)
        insert into public.kb_chunks (document_id, clinic_id, source_id, doc_type, language,
                                      heading, content, embedding, content_hash)
        select d.id, c.id, %(sid)s, 'faq', %(lang)s, %(sid)s, %(text)s,
               %(vec)s::extensions.vector, 'h'
          from c, d
        """,
        {
            "clinic": clinic,
            "sid": source_id,
            "text": text,
            "vec": to_pgvector(vector),
            "lang": language,
        },
    )


@pytest.fixture
def kb(conn: psycopg.Connection[Any], other_clinic: str) -> str:
    _add(
        conn,
        other_clinic,
        "AFTER-FILLING",
        "After a filling, wait two hours before eating.",
        _axis(0),
    )
    _add(conn, other_clinic, "KIDS", "We see children from one year old.", _axis(1))
    _add(conn, other_clinic, "THIQA", "Thiqa members are billed directly.", _axis(2))
    _add(conn, other_clinic, "SEDATION", "Sedation is available for anxious patients.", _axis(3))
    return other_clinic


def _search(
    conn: psycopg.Connection[Any], clinic: str, query: str, vec: list[float] | None, **kw: Any
) -> Any:
    return call(
        conn,
        "search_knowledge_base",
        p_clinic=clinic,
        p_query=query,
        p_embedding=None if vec is None else to_pgvector(vec),
        **kw,
    )


def _ids(res: dict[str, Any]) -> list[str]:
    return [r["source_id"] for r in res["results"]]


def test_meaning_ranks_the_closest_passage_first(conn: psycopg.Connection[Any], kb: str) -> None:
    res = _search(conn, kb, "my child is small", _axis(1))
    assert res["search"] == "hybrid"
    assert _ids(res)[0] == "KIDS"
    assert len(res["results"]) == 3  # the agent sees three
    assert set(res["results"][0]) == {"source_id", "title", "text", "similarity", "matched_by"}


def test_an_exact_word_breaks_a_tie_in_meaning(conn: psycopg.Connection[Any], kb: str) -> None:
    # The vector sits exactly between KIDS and THIQA; only THIQA has the word.
    res = _search(conn, kb, "Thiqa", _axis(1, 2))
    assert _ids(res)[0] == "THIQA"
    assert res["results"][0]["matched_by"] == ["meaning", "keywords"]


def test_hybrid_keywords_need_every_word(conn: psycopg.Connection[Any], kb: str) -> None:
    # 'anxious' alone would match SEDATION; with 'dog' too, nothing contains both,
    # so keywords add nothing and meaning (KIDS) decides. See the migration.
    res = _search(conn, kb, "anxious dog", _axis(1))
    assert _ids(res)[0] == "KIDS"
    assert all(r["matched_by"] == ["meaning"] for r in res["results"])


def test_without_an_embedding_keywords_alone_still_answer(
    conn: psycopg.Connection[Any], kb: str
) -> None:
    # Embedding service down: the call must still get an answer. Any word counts.
    res = _search(conn, kb, "can I eat after my fillings, or bring my dog?", None)
    assert res["search"] == "keywords_only"
    assert _ids(res) == ["AFTER-FILLING"]  # 'fillings' -> 'fill': stemming works


def test_another_clinics_passages_never_appear(conn: psycopg.Connection[Any], kb: str) -> None:
    _add(conn, CLINIC, "SOMEONE-ELSES", "Thiqa members are billed directly.", _axis(2))
    for vec in (_axis(2), None):
        assert "SOMEONE-ELSES" not in _ids(_search(conn, kb, "Thiqa", vec))


def test_only_the_callers_language(conn: psycopg.Connection[Any], kb: str) -> None:
    _add(conn, kb, "KIDS-AR", "نستقبل الأطفال من عمر سنة", _axis(1), language="ar")
    assert "KIDS-AR" not in _ids(_search(conn, kb, "children", _axis(1)))
    assert _ids(_search(conn, kb, "", _axis(1), p_language="ar")) == ["KIDS-AR"]


def test_nothing_to_search_returns_an_empty_list(conn: psycopg.Connection[Any], kb: str) -> None:
    assert _search(conn, kb, "what is it?", None)["results"] == []  # only stop words


def test_the_limit_is_capped_for_voice(conn: psycopg.Connection[Any], kb: str) -> None:
    assert len(_search(conn, kb, "", _axis(0), p_limit=50)["results"]) == 4  # all four, max 5


def test_an_unknown_clinic_is_a_loud_error(conn: psycopg.Connection[Any]) -> None:
    with pytest.raises(psycopg.errors.NoDataFound):
        _search(conn, "NOPE", "x", None)
