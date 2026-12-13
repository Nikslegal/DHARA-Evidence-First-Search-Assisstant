"""Offline tests for local chunk retrieval using temporary SQLite databases."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pytest
from sqlalchemy import inspect

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.models.chunks import DocumentChunk
from app.models.crawl import Base, CrawlUrlState, CrawledDocument
from app.retrieval.engine import search_chunks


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


@pytest.mark.parametrize("top_k", [0, -1])
def test_search_rejects_invalid_top_k(top_k: int, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="top_k must be a positive integer"):
        search_chunks("fixture", top_k=top_k, db_path=tmp_path / "invalid.db")
