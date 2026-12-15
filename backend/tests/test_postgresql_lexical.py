"""Opt-in PostgreSQL lexical integration tests.

Set DHARA_TEST_POSTGRES_URL to a dedicated disposable/test database whose name
contains "test". These tests never use DATABASE_URL and never clean or reset a
database; fixture rows are uniquely named and removed individually.
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_db_engine, create_session_factory
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument
from app.retrieval.engine import (
    _postgresql_query_terms,
    search_chunks,
    search_chunks_postgresql_with_scores,
)


_TEST_DATABASE_URL = os.environ.get("DHARA_TEST_POSTGRES_URL")
_REQUIRES_POSTGRES = pytest.mark.skipif(
    not _TEST_DATABASE_URL,
    reason="set DHARA_TEST_POSTGRES_URL to enable isolated PostgreSQL integration tests",
)


def test_postgresql_tokenizer_preserves_dependent_vowel_signs() -> None:
    assert _postgresql_query_terms("कृत्रिम परीक्षण") == ["कृत्रिम", "परीक्षण"]


def test_postgresql_tokenizer_preserves_devanagari_conjuncts_and_virama() -> None:
    assert _postgresql_query_terms("क्षेत्र बैंक") == ["क्षेत्र", "बैंक"]
    # ZWJ may occur after virama in valid conjunct spellings; retain it in-token.
    assert _postgresql_query_terms("क्\u200dषेत्र") == ["क्\u200dषेत्र"]


def test_postgresql_tokenizer_preserves_hinglish_order_and_deduplicates() -> None:
    assert _postgresql_query_terms("बैंक account खाते account") == [
        "बैंक",
        "account",
        "खाते",
    ]


def test_postgresql_tokenizer_keeps_existing_english_tokenization() -> None:
    assert _postgresql_query_terms("Alpha_beta alpha-beta 123 alpha") == [
        "Alpha",
        "beta",
        "alpha",
        "123",
    ]


def test_postgresql_search_binds_complete_hindi_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://fixture:never-print@example.invalid:5432/dhara_test"
    )
    captured: dict[str, object] = {}

    class EmptyResult:
        def mappings(self):
            return self

        def all(self):
            return []

    class FakeSession:
        def execute(self, statement, parameters):
            captured["sql"] = str(statement)
            captured["parameters"] = parameters
            return EmptyResult()

    @contextmanager
    def fake_session():
        yield FakeSession()

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: fake_session())
    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        assert search_chunks_postgresql_with_scores(
            "कृत्रिम परीक्षण", database=database
        ) == []
        assert captured["parameters"] == {
            "query": "कृत्रिम परीक्षण",
            "top_k": 5,
        }
        assert ":query" in captured["sql"]
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def database() -> DatabaseRuntime:
    """Upgrade and connect only to the explicitly named test database."""
    assert _TEST_DATABASE_URL is not None
    test_url = make_url(_TEST_DATABASE_URL)
    if test_url.get_backend_name() != "postgresql":
        pytest.fail("DHARA_TEST_POSTGRES_URL must use PostgreSQL")
    if "test" not in (test_url.database or "").lower():
        pytest.fail("DHARA_TEST_POSTGRES_URL database name must contain 'test'")

    configured_url = get_settings().database_url
    if configured_url:
        configured = make_url(configured_url)
        if (
            configured.host == test_url.host
            and configured.port == test_url.port
            and configured.database == test_url.database
        ):
            pytest.fail("DHARA_TEST_POSTGRES_URL must not point to the application database")

    engine = create_db_engine(_TEST_DATABASE_URL)
    if engine.dialect.name != "postgresql":
        engine.dispose()
        pytest.fail("PostgreSQL integration tests require a PostgreSQL engine")

    get_settings.cache_clear()
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
    try:
        try:
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            command.upgrade(config, "head")
        finally:
            if previous_database_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous_database_url
            get_settings.cache_clear()
        yield DatabaseRuntime(engine, create_session_factory(engine))
    finally:
        engine.dispose()


@_REQUIRES_POSTGRES
def test_postgresql_migration_installs_vector_column_trigger_and_gin_index(
    database: DatabaseRuntime,
) -> None:
    inspector = inspect(database.engine)
    columns = {column["name"]: column for column in inspector.get_columns("document_chunks")}
    assert columns["search_vector"]["nullable"] is False
    assert "tsvector" in str(columns["search_vector"]["type"]).lower()
    with database.engine.connect() as connection:
        index_definition = connection.exec_driver_sql(
            """SELECT indexdef FROM pg_indexes
               WHERE tablename = 'document_chunks'
                 AND indexname = 'ix_document_chunks_search_vector'"""
        ).scalar_one()
        trigger = connection.exec_driver_sql(
            """SELECT 1 FROM pg_trigger
               WHERE tgname = 'trg_document_chunks_search_vector_sync'
                 AND NOT tgisinternal"""
        ).scalar_one_or_none()
    assert "using gin" in index_definition.lower()
    assert trigger == 1


@_REQUIRES_POSTGRES
def test_postgresql_lexical_search_matches_ranks_and_preserves_provenance(
    database: DatabaseRuntime,
) -> None:
    marker = uuid4().hex
    normalized_url = f"https://fixture.invalid/postgresql-lexical/{marker}"
    now = datetime.now(UTC)
    matching_text = f"Synthetic fixture {marker} account reference evidence."
    content_hash = hashlib.sha256(matching_text.encode("utf-8")).hexdigest()
    document_id: int | None = None
    chunk_ids: list[int] = []
    hindi_chunk_id: int | None = None

    try:
        with database.transaction() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=normalized_url,
                    original_url=normalized_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="success",
                )
            )
            document = CrawledDocument(
                normalized_url=normalized_url,
                source_url=normalized_url,
                final_url=normalized_url,
                canonical_url=normalized_url,
                category="fixture",
                content_type="text/plain",
                title="Synthetic lexical fixture; not bank content",
                headings_json="[]",
                extracted_text=matching_text,
                extractor_used="test-fixture",
                word_count=7,
                content_sha256=content_hash,
                fetched_at=now,
            )
            session.add(document)
            session.flush()
            document_id = document.id
            fixture_texts = (
                matching_text,
                matching_text,
                f"कृत्रिम परीक्षण evidence {marker} संदर्भ जानकारी",
            )
            for chunk_index, text in enumerate(fixture_texts):
                chunk = DocumentChunk(
                    document_id=document.id,
                    chunk_index=chunk_index,
                    chunk_hash=hashlib.sha256(f"{marker}:{chunk_index}".encode()).hexdigest(),
                    text=text,
                    token_count=7,
                    char_count=len(text),
                    source_url=normalized_url,
                    canonical_url=normalized_url,
                    title="Synthetic lexical fixture; not bank content",
                    category="fixture",
                    content_sha256=content_hash,
                    fetched_at=now,
                )
                session.add(chunk)
                session.flush()
                if chunk_index < 2:
                    chunk_ids.append(chunk.id)
                else:
                    hindi_chunk_id = chunk.id

        query = f"Synthetic {marker} account reference"
        results = search_chunks_postgresql_with_scores(
            query, top_k=5, database=database
        )
        fixture_results = [result for result in results if result.document_id == document_id]
        assert [result.chunk_id for result in fixture_results] == chunk_ids
        assert fixture_results[0].ts_rank_cd_score == fixture_results[1].ts_rank_cd_score
        assert all(result.source_url == normalized_url for result in fixture_results)
        assert all(result.canonical_url == normalized_url for result in fixture_results)
        assert all(result.content_sha256 == content_hash for result in fixture_results)
        assert all(result.fetched_at.replace(tzinfo=UTC) == now for result in fixture_results)

        dispatched = search_chunks(query, top_k=5, database=database)
        assert [result.chunk_id for result in dispatched] == [
            result.chunk_id for result in fixture_results
        ]
        assert search_chunks_postgresql_with_scores(
            f"unmatchedtoken{marker}", database=database
        ) == []
        assert hindi_chunk_id is not None
        hindi_results = search_chunks_postgresql_with_scores(
            f"कृत्रिम परीक्षण {marker}", database=database
        )
        assert [result.chunk_id for result in hindi_results] == [hindi_chunk_id]
        hinglish_results = search_chunks_postgresql_with_scores(
            f"कृत्रिम evidence {marker}", database=database
        )
        assert [result.chunk_id for result in hinglish_results] == [hindi_chunk_id]
        assert search_chunks_postgresql_with_scores("!!!", database=database) == []
        assert search_chunks("", database=database) == []
    finally:
        if document_id is not None:
            with database.transaction() as session:
                document = session.get(CrawledDocument, document_id)
                if document is not None:
                    session.delete(document)
                url_state = session.get(CrawlUrlState, normalized_url)
                if url_state is not None:
                    session.delete(url_state)


def test_postgresql_lexical_retrieval_requires_an_explicit_database() -> None:
    with pytest.raises(DatabaseUnavailableError, match="explicit database runtime"):
        search_chunks_postgresql_with_scores("synthetic fixture", database=None)


def test_postgresql_lexical_database_errors_are_reported_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://fixture:never-print@example.invalid:5432/dhara_test"
    )

    @contextmanager
    def failed_session():
        raise OperationalError("SELECT", {}, RuntimeError("secret-password"))
        yield  # pragma: no cover - makes this a generator context manager

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: failed_session())
    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        with pytest.raises(DatabaseUnavailableError) as error:
            search_chunks_postgresql_with_scores("synthetic fixture", database=database)
        assert error.value.public_detail == "PostgreSQL lexical retrieval could not complete."
        assert "secret-password" not in str(error.value)
    finally:
        engine.dispose()


@_REQUIRES_POSTGRES
def test_postgresql_runtime_transaction_rolls_back_failed_fixture_write(
    database: DatabaseRuntime,
) -> None:
    normalized_url = f"https://fixture.invalid/rollback/{uuid4().hex}"
    with pytest.raises(RuntimeError, match="synthetic rollback"):
        with database.transaction() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=normalized_url,
                    original_url=normalized_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="pending",
                )
            )
            session.flush()
            raise RuntimeError("synthetic rollback")

    with database.session() as session:
        assert session.get(CrawlUrlState, normalized_url) is None
