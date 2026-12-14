"""Offline tests for local chunk retrieval using temporary SQLite databases."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pytest
from sqlalchemy import delete, inspect, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.models.chunks import DocumentChunk
from app.models.crawl import Base, CrawlUrlState, CrawledDocument
from app.retrieval.engine import search_chunks, search_chunks_with_scores
from app.schemas.retrieval import RetrievedChunk


def _seed_chunks(db_path: Path, chunk_texts: list[str]) -> datetime:
    fetched_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        source_url = "https://fixture.invalid/retrieval"
        session.add(
            CrawlUrlState(
                normalized_url=source_url,
                original_url=source_url,
                category="pdf",
                sitemap_source="offline-fixture",
                status="success",
            )
        )
        document = CrawledDocument(
            normalized_url=source_url,
            source_url=source_url,
            final_url=source_url,
            canonical_url="https://fixture.invalid/canonical",
            category="pdf",
            content_type="application/pdf",
            title="Synthetic fixture title",
            headings_json="[]",
            extracted_text="Synthetic fixture document; not bank content.",
            extractor_used="offline-test",
            word_count=6,
            page_count=1,
            content_sha256=hashlib.sha256(b"synthetic fixture").hexdigest(),
            fetched_at=fetched_at,
        )
        session.add(document)
        session.flush()
        for index, text in enumerate(chunk_texts):
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    chunk_index=index,
                    chunk_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    text=text,
                    token_count=len(text.split()),
                    char_count=len(text),
                    source_url=source_url,
                    canonical_url="https://fixture.invalid/canonical",
                    title="Synthetic fixture title",
                    category="pdf",
                    section_heading="Fixture section",
                    page_number=1,
                    content_sha256=document.content_sha256,
                    fetched_at=fetched_at,
                )
            )
    engine.dispose()
    return fetched_at


def test_search_initializes_existing_schema_and_returns_empty_for_no_chunks(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "empty.db"

    assert search_chunks("fixture", db_path=db_path) == []

    engine = create_sqlite_engine(db_path)
    assert "document_chunks" in Base.metadata.tables
    assert inspect(engine).has_table("document_chunks")
    engine.dispose()


def test_search_reads_matching_chunks_and_preserves_provenance(tmp_path: Path) -> None:
    db_path = tmp_path / "retrieval.db"
    fetched_at = _seed_chunks(
        db_path,
        [
            "Synthetic fixture evidence contains alpha and beta.",
            "Synthetic fixture evidence mentions gamma only.",
            "Other synthetic fixture evidence contains alpha beta.",
        ],
    )

    results = search_chunks("ALPHA beta", top_k=2, db_path=db_path)

    assert len(results) == 2
    assert [result.chunk_index for result in results] == [0, 2]
    first = results[0]
    assert first.text == "Synthetic fixture evidence contains alpha and beta."
    assert first.source_url == "https://fixture.invalid/retrieval"
    assert first.canonical_url == "https://fixture.invalid/canonical"
    assert first.title == "Synthetic fixture title"
    assert first.category == "pdf"
    assert first.section_heading == "Fixture section"
    assert first.page_number == 1
    assert first.content_sha256 == hashlib.sha256(b"synthetic fixture").hexdigest()
    assert first.fetched_at == fetched_at.replace(tzinfo=None)


def test_score_bearing_search_preserves_existing_bm25_order_and_wrapper_type(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "bm25-scores.db"
    _seed_chunks(
        db_path,
        [
            "alpha beta",
            "alpha beta " + "irrelevant " * 40,
            "alpha beta alpha beta alpha beta",
        ],
    )

    scored = search_chunks_with_scores("alpha beta", top_k=3, db_path=db_path)
    existing_api = search_chunks("alpha beta", top_k=3, db_path=db_path)

    assert [chunk.chunk_id for chunk in scored] == [chunk.chunk_id for chunk in existing_api]
    assert [chunk.bm25_score for chunk in scored] == sorted(
        chunk.bm25_score for chunk in scored
    )
    assert all(type(chunk) is RetrievedChunk for chunk in existing_api)


def test_search_backfills_existing_chunks_and_repeated_initialization_is_idempotent(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "backfill.db"
    _seed_chunks(db_path, ["alpha evidence", "alpha evidence repeated"])

    first = search_chunks("alpha", db_path=db_path)
    second = search_chunks("alpha", db_path=db_path)

    assert [item.chunk_id for item in first] == [item.chunk_id for item in second]
    assert len(first) == 2


def test_empty_database_initializes_fts_table(tmp_path: Path) -> None:
    db_path = tmp_path / "empty-fts.db"
    assert search_chunks("", db_path=db_path) == []

    engine = create_sqlite_engine(db_path)
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='document_chunks_fts'"
        ).scalar_one_or_none() is None  # Empty queries return before opening the DB.
    engine.dispose()

    assert search_chunks("fixture", db_path=db_path) == []
    engine = create_sqlite_engine(db_path)
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='document_chunks_fts'"
        ).scalar_one() == "document_chunks_fts"
    engine.dispose()


def test_search_ranks_better_bm25_matches_first_and_limits_results(tmp_path: Path) -> None:
    db_path = tmp_path / "ranking.db"
    _seed_chunks(
        db_path,
        [
            "alpha beta",
            "alpha beta " + "irrelevant " * 80,
            "alpha beta alpha beta alpha beta",
        ],
    )

    results = search_chunks("alpha beta", top_k=2, db_path=db_path)

    assert len(results) == 2
    assert results[0].text == "alpha beta alpha beta alpha beta"
    assert results[1].text == "alpha beta"


def test_fts_triggers_sync_insert_update_and_delete(tmp_path: Path) -> None:
    db_path = tmp_path / "triggers.db"
    _seed_chunks(db_path, ["originaltoken evidence"])
    assert len(search_chunks("originaltoken", db_path=db_path)) == 1

    engine = create_sqlite_engine(db_path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        chunk = session.scalar(select(DocumentChunk))
        assert chunk is not None
        chunk.text = "updatedtoken evidence"

    assert search_chunks("originaltoken", db_path=db_path) == []
    assert len(search_chunks("updatedtoken", db_path=db_path)) == 1

    with factory.begin() as session:
        chunk = session.scalar(select(DocumentChunk))
        assert chunk is not None
        session.delete(chunk)

    assert search_chunks("updatedtoken", db_path=db_path) == []
    engine.dispose()


def test_indexer_style_delete_and_reinsert_keeps_one_search_result(tmp_path: Path) -> None:
    db_path = tmp_path / "replacement.db"
    _seed_chunks(db_path, ["oldreplacement evidence"])
    assert len(search_chunks("oldreplacement", db_path=db_path)) == 1

    engine = create_sqlite_engine(db_path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        existing = session.scalar(select(DocumentChunk))
        assert existing is not None
        replacement = DocumentChunk(
            document_id=existing.document_id,
            chunk_index=existing.chunk_index,
            chunk_hash=hashlib.sha256(b"newreplacement evidence").hexdigest(),
            text="newreplacement evidence",
            token_count=2,
            char_count=23,
            source_url=existing.source_url,
            canonical_url=existing.canonical_url,
            title=existing.title,
            category=existing.category,
            section_heading=existing.section_heading,
            page_number=existing.page_number,
            content_sha256=existing.content_sha256,
            fetched_at=existing.fetched_at,
        )
        session.execute(delete(DocumentChunk).where(DocumentChunk.id == existing.id))
        session.add(replacement)

    assert search_chunks("oldreplacement", db_path=db_path) == []
    found = search_chunks("newreplacement", db_path=db_path)
    assert len(found) == 1
    assert found[0].text == "newreplacement evidence"
    engine.dispose()


@pytest.mark.parametrize("query", ["!!!", "...", "\" OR * NEAR(", "alpha:beta"])
def test_query_syntax_is_treated_as_tokens_not_fts_operators(
    query: str, tmp_path: Path
) -> None:
    db_path = tmp_path / "safe-query.db"
    _seed_chunks(db_path, ["alpha beta evidence"])

    results = search_chunks(query, db_path=db_path)
    if query in {"!!!", "...", "\" OR * NEAR("}:
        assert results == []
    else:
        assert len(results) == 1


def test_multilingual_fts_query(tmp_path: Path) -> None:
    db_path = tmp_path / "multilingual.db"
    _seed_chunks(db_path, ["बैंक सुविधा जानकारी"])
    assert len(search_chunks("बैंक सुविधा", db_path=db_path)) == 1


@pytest.mark.parametrize("top_k", [0, -1, True, 1.5])
def test_search_rejects_invalid_top_k(top_k: int, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="top_k must be a positive integer"):
        search_chunks("fixture", top_k=top_k, db_path=tmp_path / "invalid.db")


def test_search_rejects_non_string_query(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="query must be a string"):
        search_chunks(None, db_path=tmp_path / "invalid-query.db")  # type: ignore[arg-type]
