"""Temporary-database tests for excluded and source-absent document controls.

These tests never call a public publisher or connect to PostgreSQL. The expected
failures document gaps in current indexing/reconciliation behavior.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import pytest
from sqlalchemy import func, select

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.database.session import (
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.ingestion.indexer import run_indexing_pipeline
from app.ingestion.pipeline import sync_inventory_to_db
from app.ingestion.postgresql_publisher import PublishSummary, _sync_documents
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument
from app.crawler.robots import parse_robots_txt


class FixtureEmbedder:
    model_id = "fixture/security-test"
    dimension = 384

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [[1.0, *([0.0] * (self.dimension - 1))] for _ in passages]


def _database(path: Path) -> DatabaseRuntime:
    engine = create_sqlite_engine(path)
    init_db(engine)
    return DatabaseRuntime(engine, create_session_factory(engine))


def _insert_document(
    database: DatabaseRuntime,
    url: str,
    *,
    status: str,
    status_reason: str | None = None,
) -> None:
    text = "Synthetic document text used only by the security regression suite."
    with database.transaction() as session:
        session.add(
            CrawlUrlState(
                normalized_url=url,
                original_url=url,
                category="html",
                sitemap_source="synthetic-security-fixture",
                status=status,
                status_reason=status_reason,
            )
        )
        session.add(
            CrawledDocument(
                normalized_url=url,
                source_url=url,
                final_url=url,
                category="html",
                content_type="text/html",
                title="Synthetic security fixture",
                headings_json="[]",
                extracted_text=text,
                extractor_used="synthetic-test",
                word_count=len(text.split()),
                content_sha256=hashlib.sha256(text.encode()).hexdigest(),
                fetched_at=datetime.now(timezone.utc),
            )
        )


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("skipped", "excluded_by_inventory"),
        ("failed", "synthetic_fetch_failure"),
        ("pending", "not_yet_crawled"),
    ],
)
def test_ineligible_document_cannot_create_searchable_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    reason: str,
) -> None:
    database_path = tmp_path / "excluded-document.sqlite3"
    database = _database(database_path)
    try:
        _insert_document(
            database,
            "https://fixture.invalid/synthetic-excluded-document",
            status=status,
            status_reason=reason,
        )
    finally:
        database.engine.dispose()

    settings = Settings(
        _env_file=None,
        crawler_sqlite_path=str(database_path),
        chunk_target_tokens=40,
        chunk_max_tokens=50,
        chunk_overlap_tokens=0,
    )
    monkeypatch.setattr(
        "app.ingestion.indexer.get_settings",
        lambda: settings,
    )
    summary = run_indexing_pipeline(
        db_path=database_path,
        embedder=FixtureEmbedder(),
    )

    engine = create_sqlite_engine(database_path)
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            chunk_count = session.scalar(select(func.count()).select_from(DocumentChunk))
            stored_document = session.scalar(select(CrawledDocument))
            stored_state = session.scalar(select(CrawlUrlState))
    finally:
        engine.dispose()

    assert chunk_count == 0
    assert summary.documents_scanned == 1
    assert stored_document is not None
    assert stored_state is not None
    assert stored_state.status == status
    assert stored_state.status_reason == reason


def test_existing_chunks_are_removed_after_crawl_state_becomes_ineligible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "newly-excluded-document.sqlite3"
    database = _database(database_path)
    url = "https://fixture.invalid/synthetic-newly-excluded-document"
    inventory_path = tmp_path / "excluded-inventory.csv"
    try:
        _insert_document(database, url, status="success", status_reason="ok")
    finally:
        database.engine.dispose()

    settings = Settings(
        _env_file=None,
        crawler_sqlite_path=str(database_path),
        chunk_target_tokens=40,
        chunk_max_tokens=50,
        chunk_overlap_tokens=0,
    )
    monkeypatch.setattr("app.ingestion.indexer.get_settings", lambda: settings)
    first = run_indexing_pipeline(db_path=database_path, embedder=FixtureEmbedder())
    assert first.total_chunks_in_db > 0

    with inventory_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("normalized_url", "eligible", "exclusion_reasons"),
        )
        writer.writeheader()
        writer.writerow(
            {
                "normalized_url": url,
                "eligible": "false",
                "exclusion_reasons": "excluded_by_inventory",
            }
        )

    engine = create_sqlite_engine(database_path)
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            sync_result = sync_inventory_to_db(
                session,
                inventory_path,
                allowed_hosts={"fixture.invalid"},
                robots_doc=parse_robots_txt(
                    "User-agent: *\nAllow: /\n",
                    source_url="https://fixture.invalid/robots.txt",
                ),
                user_agent="DHARA-security-test",
            )
            assert sync_result["skipped_marked"] == 1
    finally:
        engine.dispose()

    second = run_indexing_pipeline(db_path=database_path, embedder=FixtureEmbedder())
    engine = create_sqlite_engine(database_path)
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            chunk_count = session.scalar(select(func.count()).select_from(DocumentChunk))
            stored_document = session.scalar(select(CrawledDocument))
            stored_state = session.get(CrawlUrlState, url)
    finally:
        engine.dispose()

    assert second.chunks_deleted == first.total_chunks_in_db
    assert second.total_chunks_in_db == 0
    assert chunk_count == 0
    assert stored_document is not None
    assert stored_state is not None
    assert stored_state.status == "skipped"
    assert stored_state.status_reason == "excluded_by_inventory"


@pytest.mark.xfail(
    strict=True,
    reason="the publisher helper currently does not delete source-absent target documents",
)
def test_source_absent_document_is_not_retained_by_reconciliation_helper(
    tmp_path: Path,
) -> None:
    source = _database(tmp_path / "empty-source.sqlite3")
    target = _database(tmp_path / "target-with-stale-document.sqlite3")
    try:
        _insert_document(
            target,
            "https://fixture.invalid/synthetic-stale-document",
            status="success",
        )
        with source.session() as source_session, target.transaction() as target_session:
            _sync_documents(
                source_session,
                target_session,
                PublishSummary(),
                expected_model="fixture/security-test",
                expected_dimension=384,
            )
        with target.session() as session:
            remaining = session.scalar(
                select(func.count()).select_from(CrawledDocument)
            )
        assert remaining == 0
    finally:
        source.engine.dispose()
        target.engine.dispose()


@pytest.mark.integration
@pytest.mark.skip(
    reason="live PostgreSQL reconciliation requires publisher execution, prohibited by this test plan",
)
def test_postgresql_source_absent_rows_are_reconciled_only_in_isolated_test_runtime() -> None:
    """Reserved for a future non-publishing/read-only PostgreSQL reconciliation harness."""
