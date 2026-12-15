"""Temporary SQLite tests for the source metadata loader."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3

import pytest

from app.database.runtime import DatabaseRuntime
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.evidence.source_metadata import load_source_metadata
from app.models.crawl import CrawlUrlState, CrawledDocument


def test_empty_document_ids_do_not_open_database(monkeypatch) -> None:
    def fail_if_called(*args, **kwargs):
        raise AssertionError("database must not be opened for empty IDs")

    monkeypatch.setattr(sqlite3, "connect", fail_if_called)
    assert load_source_metadata([], db_path=None) == {}


def test_nonempty_ids_require_explicit_database_path() -> None:
    with pytest.raises(ValueError, match="db_path is required"):
        load_source_metadata([1])


def test_missing_database_does_not_create_parent_or_file(tmp_path: Path) -> None:
    missing_parent = tmp_path / "missing-parent"
    missing_db = missing_parent / "missing.db"
    with pytest.raises(FileNotFoundError, match="does not exist"):
        load_source_metadata([1], db_path=missing_db)
    assert not missing_parent.exists()
    assert not missing_db.exists()


def _seed_document(db_path: Path, *, with_state_metadata: bool = True) -> None:
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    stamp = datetime(2026, 2, 3, 4, 5, 6)
    with session_factory() as session:
        state = CrawlUrlState(
            normalized_url="https://fixture.invalid/doc",
            original_url="https://fixture.invalid/doc",
            category="html",
            sitemap_source="synthetic fixture",
            lastmod="2026-01-01T00:00:00Z" if with_state_metadata else None,
            status="fetched",
            final_url="https://fixture.invalid/final" if with_state_metadata else None,
            canonical_url="https://fixture.invalid/canonical" if with_state_metadata else None,
            etag='"fixture-etag"' if with_state_metadata else None,
            last_modified_header=(
                "Wed, 01 Jan 2025 00:00:00 GMT" if with_state_metadata else None
            ),
            fetched_at=stamp if with_state_metadata else None,
        )
        session.add(state)
        document = CrawledDocument(
            normalized_url="https://fixture.invalid/doc",
            source_url="https://fixture.invalid/doc",
            final_url="https://fixture.invalid/final",
            canonical_url="https://fixture.invalid/canonical",
            category="html",
            content_type="text/html",
            title="Synthetic title",
            published_at="2024-12-31",
            extracted_text="synthetic offline document",
            extractor_used="fixture",
            word_count=3,
            content_sha256="c" * 64,
            fetched_at=stamp,
        )
        session.add(document)
        session.commit()
    engine.dispose()


def test_batched_metadata_lookup_preserves_distinct_raw_fields(tmp_path: Path) -> None:
    db_path = tmp_path / "metadata-fixture.db"
    _seed_document(db_path)

    metadata = load_source_metadata([1, 1, 999], db_path=db_path)

    assert set(metadata) == {1}
    source = metadata[1]
    assert source.document_id == 1
    assert source.title == "Synthetic title"
    assert source.source_url == "https://fixture.invalid/doc"
    assert source.final_url == "https://fixture.invalid/final"
    assert source.canonical_url == "https://fixture.invalid/canonical"
    assert source.published_at == "2024-12-31"
    assert source.lastmod == "2026-01-01T00:00:00Z"
    assert source.last_modified_header == "Wed, 01 Jan 2025 00:00:00 GMT"
    assert source.etag == '"fixture-etag"'
    assert source.url_state_final_url == "https://fixture.invalid/final"
    assert source.url_state_canonical_url == "https://fixture.invalid/canonical"
    assert source.fetched_at == datetime(2026, 2, 3, 4, 5, 6)
    assert source.content_sha256 == "c" * 64


def test_read_only_lookup_does_not_change_sqlite_journal_mode(tmp_path: Path) -> None:
    db_path = tmp_path / "read-only-fixture.db"
    _seed_document(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("PRAGMA journal_mode=DELETE")

    load_source_metadata([1], db_path=db_path)

    with sqlite3.connect(db_path) as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    assert journal_mode.lower() == "delete"


def test_missing_crawl_state_fields_are_returned_as_none(tmp_path: Path) -> None:
    db_path = tmp_path / "metadata-fields-missing.db"
    _seed_document(db_path, with_state_metadata=False)

    source = load_source_metadata([1], db_path=db_path)[1]

    assert source.title == "Synthetic title"
    assert source.published_at == "2024-12-31"
    assert source.final_url == "https://fixture.invalid/final"
    assert source.canonical_url == "https://fixture.invalid/canonical"
    assert source.fetched_at == datetime(2026, 2, 3, 4, 5, 6)
    assert source.lastmod is None
    assert source.last_modified_header is None
    assert source.etag is None


def test_application_database_runtime_uses_a_short_lived_sqlalchemy_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "runtime-metadata.sqlite"
    _seed_document(db_path)
    engine = create_sqlite_engine(db_path)
    database = DatabaseRuntime(engine, create_session_factory(engine))

    def reject_sqlite_direct_connection(*_args, **_kwargs):
        raise AssertionError("app metadata path should use its SQLAlchemy session factory")

    monkeypatch.setattr(sqlite3, "connect", reject_sqlite_direct_connection)
    try:
        metadata = load_source_metadata([1], database=database)
    finally:
        engine.dispose()

    assert metadata[1].title == "Synthetic title"
    assert metadata[1].lastmod == "2026-01-01T00:00:00Z"
