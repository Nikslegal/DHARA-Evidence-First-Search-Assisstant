"""Isolated SQLite-to-PostgreSQL publishing workflow tests."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Generator
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.runtime import DatabaseRuntime  # noqa: E402
from app.database.session import (  # noqa: E402
    create_db_engine,
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.ingestion.postgresql_publisher import (  # noqa: E402
    EXPECTED_ALEMBIC_REVISION,
    _publish_sqlite_to_database,
    _validate_postgresql_target,
    publish_sqlite_to_postgresql,
)
from app.core.config import get_settings  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import (  # noqa: E402
    CrawlUrlState,
    CrawledDocument,
    DocumentPage,
)
from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID  # noqa: E402


_TEST_POSTGRES_URL = os.environ.get("DHARA_TEST_POSTGRES_URL")
_REQUIRES_POSTGRES = pytest.mark.skipif(
    not _TEST_POSTGRES_URL,
    reason="set DHARA_TEST_POSTGRES_URL to enable isolated PostgreSQL publisher tests",
)
_FIXTURE_URL = "https://fixture.invalid/publisher"
_FIXTURE_TEXT = "Synthetic publisher fixture; not bank content."
_FETCHED_AT = datetime(2026, 2, 3, 4, 5, tzinfo=timezone.utc)


@contextmanager
def _database(path: Path) -> Generator[DatabaseRuntime, None, None]:
    engine = create_sqlite_engine(path)
    init_db(engine)
    try:
        yield DatabaseRuntime(engine, create_session_factory(engine))
    finally:
        engine.dispose()


@pytest.fixture
def databases(
    tmp_path: Path,
) -> Generator[tuple[Path, DatabaseRuntime, DatabaseRuntime], None, None]:
    source_path = tmp_path / "source.sqlite3"
    with _database(source_path) as source, _database(tmp_path / "target.sqlite3") as target:
        yield source_path, source, target


def _unit_vector() -> list[float]:
    return [1.0, *([0.0] * (EXPECTED_DIMENSION - 1))]


def _create_source_document(
    source: DatabaseRuntime,
    *,
    url: str = _FIXTURE_URL,
    chunks: list[dict[str, object]] | None = None,
    pages: list[tuple[int, str]] | None = None,
) -> int:
    content_hash = hashlib.sha256(_FIXTURE_TEXT.encode()).hexdigest()
    with source.transaction() as session:
        session.add(
            CrawlUrlState(
                normalized_url=url,
                original_url=f"{url}?source=fixture",
                category="pdf",
                sitemap_source="synthetic-test-fixture",
                lastmod="2026-02-01T00:00:00Z",
                status="success",
                status_reason="ok",
                http_status=200,
                final_url=f"{url}.pdf",
                canonical_url=f"{url}/canonical",
                content_type="application/pdf",
                content_sha256=content_hash,
                etag='"fixture-etag"',
                last_modified_header="fixture-last-modified",
                retry_count=1,
                fetched_at=_FETCHED_AT,
                updated_at=_FETCHED_AT,
            )
        )
        document = CrawledDocument(
            normalized_url=url,
            source_url=f"{url}?source=fixture",
            final_url=f"{url}.pdf",
            canonical_url=f"{url}/canonical",
            category="pdf",
            content_type="application/pdf",
            title="Synthetic PDF fixture",
            headings_json='[{"level":"h1","text":"Synthetic heading"}]',
            published_at="2026-01-15",
            extracted_text=_FIXTURE_TEXT,
            extractor_used="synthetic-test-fixture",
            word_count=6,
            page_count=len(pages or []),
            content_sha256=content_hash,
            fetched_at=_FETCHED_AT,
            pages=[
                DocumentPage(page_number=number, text=page_text)
                for number, page_text in (pages or [(1, "Synthetic page fixture")])
            ],
        )
        session.add(document)
        session.flush()
        for index, chunk_values in enumerate(
            chunks
            if chunks is not None
            else [
                {
                    "chunk_index": 0,
                    "chunk_hash": hashlib.sha256(b"fixture chunk 0").hexdigest(),
                    "text": "Synthetic chunk fixture.",
                    "token_count": 4,
                    "char_count": 24,
                    "section_heading": "Synthetic heading",
                    "page_number": 1,
                    "embedding_model": MODEL_ID,
                    "embedding_dim": EXPECTED_DIMENSION,
                    "embedding_json": json.dumps(_unit_vector()),
                }
            ]
        ):
            values: dict[str, object] = {
                "chunk_index": index,
                "chunk_hash": hashlib.sha256(f"fixture chunk {index}".encode()).hexdigest(),
                "text": "Synthetic chunk fixture.",
                "token_count": 4,
                "char_count": 24,
                "section_heading": "Synthetic heading",
                "page_number": 1,
                "embedding_model": MODEL_ID,
                "embedding_dim": EXPECTED_DIMENSION,
                "embedding_json": json.dumps(_unit_vector()),
            }
            values.update(chunk_values)
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    source_url=document.source_url,
                    canonical_url=document.canonical_url,
                    title=document.title,
                    category=document.category,
                    content_sha256=content_hash,
                    fetched_at=_FETCHED_AT,
                    created_at=_FETCHED_AT,
                    **values,
                )
            )
        return document.id


def _read_published(target: DatabaseRuntime, url: str = _FIXTURE_URL):
    with target.session() as session:
        document = session.scalar(
            select(CrawledDocument).where(CrawledDocument.normalized_url == url)
        )
        state = session.get(CrawlUrlState, url)
        chunks = (
            session.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == document.id)
                .order_by(DocumentChunk.chunk_index)
            ).all()
            if document is not None
            else []
        )
        pages = (
            session.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == document.id)
                .order_by(DocumentPage.page_number)
            ).all()
            if document is not None
            else []
        )
        return document, state, chunks, pages


def _publish(source_path: Path, target: DatabaseRuntime):
    return _publish_sqlite_to_database(
        source_path,
        target,
        expected_model=MODEL_ID,
        expected_dimension=EXPECTED_DIMENSION,
    )


def test_publish_is_idempotent_and_remaps_document_ids(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, source, target = databases
    source_document_id = _create_source_document(source)
    with target.transaction() as session:
        session.add(
            CrawlUrlState(
                normalized_url="https://fixture.invalid/unrelated",
                original_url="https://fixture.invalid/unrelated",
                category="html",
                sitemap_source="synthetic-test-fixture",
                status="pending",
            )
        )
        session.flush()
        session.add(
            CrawledDocument(
                normalized_url="https://fixture.invalid/unrelated",
                source_url="https://fixture.invalid/unrelated",
                final_url="https://fixture.invalid/unrelated",
                category="html",
                content_type="text/html",
                headings_json="[]",
                extracted_text="Synthetic unrelated fixture.",
                extractor_used="synthetic-test-fixture",
                word_count=3,
                content_sha256=hashlib.sha256(b"unrelated").hexdigest(),
                fetched_at=_FETCHED_AT,
            )
        )

    first = _publish(source_path, target)
    document, state, chunks, pages = _read_published(target)
    assert document is not None and state is not None
    assert document.id != source_document_id
    assert chunks[0].document_id == document.id
    assert chunks[0].embedding_json == json.dumps(_unit_vector())
    assert chunks[0].embedding_vector is None
    assert state.updated_at.replace(tzinfo=timezone.utc) == _FETCHED_AT
    assert document.source_url == f"{_FIXTURE_URL}?source=fixture"
    assert document.final_url == f"{_FIXTURE_URL}.pdf"
    assert document.headings_json == '[{"level":"h1","text":"Synthetic heading"}]'
    assert len(pages) == 1
    assert (pages[0].page_number, pages[0].text) == (1, "Synthetic page fixture")
    chunk_ids = [chunk.id for chunk in chunks]
    page_ids = [page.id for page in pages]

    second = _publish(source_path, target)
    _, _, second_chunks, second_pages = _read_published(target)

    assert first.documents_inserted == 1
    assert first.chunks_inserted == 1
    assert second.documents_inserted == 0
    assert second.documents_updated == 0
    assert second.chunks_inserted == 0
    assert second.chunks_updated == 0
    assert second.chunks_unchanged == 1
    assert [chunk.id for chunk in second_chunks] == chunk_ids
    assert [page.id for page in second_pages] == page_ids


def test_changed_document_reconciles_pages_and_chunks_by_source_index(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, source, target = databases
    source_document_id = _create_source_document(
        source,
        pages=[(1, "Original synthetic PDF page"), (2, "Old second page")],
        chunks=[
            {"chunk_index": 0, "text": "Original synthetic chunk zero."},
            {"chunk_index": 1, "text": "Original synthetic chunk one."},
        ],
    )
    _publish(source_path, target)
    original_document, _, original_chunks, _ = _read_published(target)
    assert original_document is not None
    original_document_id = original_document.id
    original_chunk_zero_id = original_chunks[0].id

    changed_text = "Updated synthetic publisher fixture; not bank content."
    changed_hash = hashlib.sha256(changed_text.encode()).hexdigest()
    with source.transaction() as session:
        document = session.get(CrawledDocument, source_document_id)
        assert document is not None
        document.extracted_text = changed_text
        document.content_sha256 = changed_hash
        document.fetched_at = datetime(2026, 4, 5, 6, 7, tzinfo=timezone.utc)
        document.page_count = 2
        document.pages.clear()
        document.pages.extend(
            [
                DocumentPage(page_number=2, text="Updated synthetic page two"),
                DocumentPage(page_number=4, text="Updated synthetic page four"),
            ]
        )
        source_chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == source_document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
        source_chunks[0].text = "Updated synthetic chunk zero."
        source_chunks[0].content_sha256 = changed_hash
        source_chunks[1].content_sha256 = changed_hash
        session.delete(source_chunks[1])
        session.add(
            DocumentChunk(
                document_id=source_document_id,
                chunk_index=2,
                chunk_hash=hashlib.sha256(b"updated chunk two").hexdigest(),
                text="New synthetic chunk two.",
                token_count=4,
                char_count=25,
                source_url=f"{_FIXTURE_URL}?source=fixture",
                canonical_url=f"{_FIXTURE_URL}/canonical",
                title="Synthetic PDF fixture",
                category="pdf",
                content_sha256=changed_hash,
                fetched_at=document.fetched_at,
                created_at=document.fetched_at,
                embedding_model=MODEL_ID,
                embedding_dim=EXPECTED_DIMENSION,
                embedding_json=json.dumps(_unit_vector()),
            )
        )

    summary = _publish(source_path, target)
    updated_document, _, updated_chunks, updated_pages = _read_published(target)
    assert updated_document is not None
    assert updated_document.id == original_document_id
    assert updated_document.extracted_text == changed_text
    assert updated_document.fetched_at.replace(tzinfo=timezone.utc) == datetime(
        2026, 4, 5, 6, 7, tzinfo=timezone.utc
    )
    assert [(page.page_number, page.text) for page in updated_pages] == [
        (2, "Updated synthetic page two"),
        (4, "Updated synthetic page four"),
    ]
    assert [(chunk.chunk_index, chunk.text) for chunk in updated_chunks] == [
        (0, "Updated synthetic chunk zero."),
        (2, "New synthetic chunk two."),
    ]
    assert updated_chunks[0].id == original_chunk_zero_id
    assert all(chunk.content_sha256 == changed_hash for chunk in updated_chunks)
    assert summary.documents_updated == 1
    assert summary.pages_deleted == 2 and summary.pages_inserted == 2
    assert summary.chunks_updated == 1
    assert summary.chunks_inserted == 1 and summary.chunks_deleted == 1


def test_missing_and_invalid_embeddings_are_reported_without_losing_metadata(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, source, target = databases
    source_document_id = _create_source_document(source)
    with source.transaction() as session:
        document = session.get(CrawledDocument, source_document_id)
        assert document is not None
        content_hash = document.content_sha256
        for index, model, dimension, raw in (
            (1, None, None, None),
            (2, MODEL_ID, EXPECTED_DIMENSION, "not-json"),
            (3, "fixture/other-model", EXPECTED_DIMENSION, json.dumps(_unit_vector())),
            (4, MODEL_ID, EXPECTED_DIMENSION - 1, json.dumps(_unit_vector())),
            (
                5,
                MODEL_ID,
                EXPECTED_DIMENSION,
                json.dumps(_unit_vector()[:-1]),
            ),
        ):
            session.add(
                DocumentChunk(
                    document_id=source_document_id,
                    chunk_index=index,
                    chunk_hash=hashlib.sha256(f"invalid {index}".encode()).hexdigest(),
                    text=f"Synthetic embedding validation chunk {index}.",
                    token_count=5,
                    char_count=42,
                    source_url=_FIXTURE_URL,
                    category="pdf",
                    content_sha256=content_hash,
                    fetched_at=_FETCHED_AT,
                    created_at=_FETCHED_AT,
                    embedding_model=model,
                    embedding_dim=dimension,
                    embedding_json=raw,
                )
            )

    summary = _publish(source_path, target)
    _, _, chunks, _ = _read_published(target)

    assert summary.embeddings_skipped == 5
    assert summary.embedding_skip_reasons == {
        "malformed_json": 1,
        "missing_embedding": 1,
        "wrong_dimension": 1,
        "wrong_model": 1,
        "wrong_metadata_dimension": 1,
    }
    assert chunks[0].embedding_json == json.dumps(_unit_vector())
    assert chunks[0].embedding_model == MODEL_ID
    assert all(chunk.embedding_vector is None for chunk in chunks[1:])
    assert chunks[1].embedding_json is None
    assert chunks[2].embedding_json == "not-json"


def test_empty_source_database_is_a_successful_noop(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, _, target = databases

    summary = _publish(source_path, target)

    assert summary.url_states_scanned == 0
    assert summary.documents_scanned == 0
    assert summary.chunks_inserted == 0


def test_stale_source_chunks_roll_back_the_entire_publish(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, source, target = databases
    source_document_id = _create_source_document(source)
    with source.transaction() as session:
        document = session.get(CrawledDocument, source_document_id)
        assert document is not None
        document.content_sha256 = hashlib.sha256(b"changed without reindex").hexdigest()

    with pytest.raises(ValueError, match="run the indexer before publishing"):
        _publish(source_path, target)

    with target.session() as session:
        assert session.scalar(select(CrawlUrlState)) is None
        assert session.scalar(select(CrawledDocument)) is None


def test_public_publisher_rejects_sqlite_target_without_fallback(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, _, target = databases

    with pytest.raises(ValueError, match="requires PostgreSQL"):
        publish_sqlite_to_postgresql(source_path, target)


class _FakeScalarResult:
    def __init__(self, values: list[str]) -> None:
        self._values = values

    def scalar_one(self) -> str:
        return self._values[0]

    def scalars(self) -> "_FakeScalarResult":
        return self

    def all(self) -> list[str]:
        return self._values


class _FakeConnection:
    def __init__(self, database_name: str, revisions: list[str]) -> None:
        self.database_name = database_name
        self.revisions = revisions

    def execute(self, statement):
        if "current_database" in str(statement):
            return _FakeScalarResult([self.database_name])
        return _FakeScalarResult(self.revisions)


def test_publisher_rejects_wrong_database_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    monkeypatch.setattr(publisher_module, "inspect", lambda _conn: SimpleNamespace(has_table=lambda _: True))
    with pytest.raises(ValueError, match="identity mismatch"):
        _validate_postgresql_target(
            _FakeConnection("reachinbox", [EXPECTED_ALEMBIC_REVISION]),
            expected_database_name="dhara",
        )


def test_publisher_rejects_missing_base_schema_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    monkeypatch.setattr(
        publisher_module,
        "inspect",
        lambda _conn: SimpleNamespace(has_table=lambda table: table != "document_chunks"),
    )
    with pytest.raises(ValueError, match="missing required base schema tables"):
        _validate_postgresql_target(
            _FakeConnection("dhara_test", [EXPECTED_ALEMBIC_REVISION]),
            expected_database_name="dhara_test",
        )


def test_publisher_checks_actual_postgresql_publishing_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    checked_tables: list[str] = []
    monkeypatch.setattr(
        publisher_module,
        "inspect",
        lambda _conn: SimpleNamespace(
            has_table=lambda table: checked_tables.append(table) or True
        ),
    )
    _validate_postgresql_target(
        _FakeConnection("dhara_test", [EXPECTED_ALEMBIC_REVISION]),
        expected_database_name="dhara_test",
    )

    expected_tables = {
        "alembic_version",
        "crawl_urls",
        "crawled_documents",
        "document_pages",
        "document_chunks",
    }
    assert set(checked_tables) == expected_tables
    assert publisher_module._REQUIRED_SOURCE_TABLES == expected_tables - {"alembic_version"}
    assert publisher_module._REQUIRED_POSTGRES_TABLES == expected_tables - {"alembic_version"}


@pytest.mark.parametrize(
    "revision",
    [
        "0003_pgvector_embedding_vector",
        "0004_conversations",
        "0005_idempotent_chat_responses",
    ],
)
def test_publisher_accepts_supported_alembic_revisions(
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    monkeypatch.setattr(publisher_module, "inspect", lambda _conn: SimpleNamespace(has_table=lambda _: True))
    _validate_postgresql_target(
        _FakeConnection("dhara_test", [revision]),
        expected_database_name="dhara_test",
    )


@pytest.mark.parametrize(
    "revision",
    [
        "0001_initial_pg",
        "0002_postgresql_lexical_search",
        "unknown_revision",
    ],
)
def test_publisher_rejects_older_or_unknown_alembic_revisions(
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    monkeypatch.setattr(publisher_module, "inspect", lambda _conn: SimpleNamespace(has_table=lambda _: True))
    with pytest.raises(ValueError, match="supported Alembic revision"):
        _validate_postgresql_target(
            _FakeConnection("dhara_test", [revision]),
            expected_database_name="dhara_test",
        )


@pytest.mark.parametrize(
    "revisions",
    [
        [],
        ["0003_pgvector_embedding_vector", "0005_idempotent_chat_responses"],
    ],
)
def test_publisher_rejects_empty_or_multiple_revision_rows(
    monkeypatch: pytest.MonkeyPatch,
    revisions: list[str],
) -> None:
    import app.ingestion.postgresql_publisher as publisher_module

    monkeypatch.setattr(publisher_module, "inspect", lambda _conn: SimpleNamespace(has_table=lambda _: True))
    with pytest.raises(ValueError, match="supported Alembic revision"):
        _validate_postgresql_target(
            _FakeConnection("dhara_test", revisions),
            expected_database_name="dhara_test",
        )


def test_revision_ancestry_fails_closed_when_migration_graph_is_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ingestion.postgresql_publisher as publisher_module
    from alembic.util.exc import CommandError

    def invalid_graph(_config):
        raise CommandError("invalid migration graph")

    monkeypatch.setattr(
        publisher_module,
        "ScriptDirectory",
        SimpleNamespace(from_config=invalid_graph),
    )
    assert publisher_module._revision_has_required_ancestor(
        "0005_idempotent_chat_responses"
    ) is False


def test_source_file_must_exist(
    tmp_path: Path,
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    _, _, target = databases

    with pytest.raises(ValueError, match="source database file does not exist"):
        _publish_sqlite_to_database(
            tmp_path / "missing.sqlite3",
            target,
            expected_model=MODEL_ID,
            expected_dimension=EXPECTED_DIMENSION,
        )


def test_publishing_excludes_postgresql_search_vector_from_generic_updates(
    databases: tuple[Path, DatabaseRuntime, DatabaseRuntime],
) -> None:
    source_path, source, target = databases
    source_document_id = _create_source_document(source)
    with source.transaction() as session:
        chunk = session.scalar(
            select(DocumentChunk).where(DocumentChunk.document_id == source_document_id)
        )
        assert chunk is not None
        chunk.search_vector = None

    _publish(source_path, target)
    _, _, chunks, _ = _read_published(target)
    assert len(chunks) == 1

    # PostgreSQL treats this trigger-maintained column as target-owned. The
    # SQLite metadata value must not overwrite it on insertion or repeat runs.
    with target.transaction() as session:
        stored = session.get(DocumentChunk, chunks[0].id)
        assert stored is not None
        stored.search_vector = "fixture trigger-owned search vector"

    first_target_search_vector = "fixture trigger-owned search vector"
    _publish(source_path, target)
    _, _, repeated_chunks, _ = _read_published(target)
    assert repeated_chunks[0].search_vector == first_target_search_vector


def test_publisher_settings_load_expected_dotenv_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "CRAWLER_SQLITE_PATH=data/fixture-crawl.db",
                "PLANNED_EMBEDDING_MODEL=fixture/dotenv-model",
                "PLANNED_EMBEDDING_DIM=384",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.crawler_sqlite_path == "data/fixture-crawl.db"
        assert settings.planned_embedding_model == "fixture/dotenv-model"
        assert settings.planned_embedding_dim == 384
    finally:
        get_settings.cache_clear()


@pytest.fixture(scope="module")
def postgres_test_database() -> Generator[DatabaseRuntime, None, None]:
    if not _TEST_POSTGRES_URL:
        pytest.skip("set DHARA_TEST_POSTGRES_URL to enable PostgreSQL publisher tests")
    url = make_url(_TEST_POSTGRES_URL)
    if url.get_backend_name() != "postgresql" or "test" not in (url.database or "").lower():
        pytest.fail("DHARA_TEST_POSTGRES_URL must name a dedicated PostgreSQL test database")

    engine = create_db_engine(_TEST_POSTGRES_URL)
    try:
        inspector = inspect(engine)
        if not inspector.has_table("document_chunks") or not inspector.has_table(
            "crawled_documents"
        ):
            pytest.fail("Dedicated PostgreSQL test database is missing the DHARA schema")
        with engine.connect() as connection:
            extension = connection.exec_driver_sql(
                "SELECT 1 FROM pg_extension WHERE extname = 'vector'"
            ).scalar_one_or_none()
        if extension != 1:
            pytest.fail("Dedicated PostgreSQL test database does not have pgvector enabled")
        yield DatabaseRuntime(engine, create_session_factory(engine))
    finally:
        engine.dispose()


@_REQUIRES_POSTGRES
def test_synthetic_sqlite_corpus_publishes_to_isolated_postgresql(
    tmp_path: Path,
    postgres_test_database: DatabaseRuntime,
) -> None:
    source_path = tmp_path / "synthetic-source.sqlite3"
    source_url = f"https://fixture.invalid/publisher/{uuid4().hex}"
    with _database(source_path) as source:
        _create_source_document(source, url=source_url)
        try:
            summary = publish_sqlite_to_postgresql(
                source_path,
                postgres_test_database,
                expected_database_name=make_url(_TEST_POSTGRES_URL).database,
            )
            document, state, chunks, pages = _read_published(
                postgres_test_database, source_url
            )
            assert document is not None and state is not None
            assert summary.documents_inserted == 1
            assert summary.chunks_inserted == 1
            assert document.normalized_url == source_url
            assert chunks[0].document_id == document.id
            assert chunks[0].embedding_vector == pytest.approx(_unit_vector())
            assert (pages[0].page_number, pages[0].text) == (
                1,
                "Synthetic page fixture",
            )
        finally:
            with postgres_test_database.transaction() as session:
                document = session.scalar(
                    select(CrawledDocument).where(
                        CrawledDocument.normalized_url == source_url
                    )
                )
                if document is not None:
                    session.delete(document)
                state = session.get(CrawlUrlState, source_url)
                if state is not None:
                    session.delete(state)


@_REQUIRES_POSTGRES
def test_concurrent_publishers_are_serialized_and_sequential_rerun_is_idempotent(
    tmp_path: Path,
    postgres_test_database: DatabaseRuntime,
) -> None:
    source_path = tmp_path / "concurrent-source.sqlite3"
    source_url = f"https://fixture.invalid/publisher/{uuid4().hex}"
    with _database(source_path) as source:
        _create_source_document(
            source,
            url=source_url,
            pages=[(1, "Page one"), (2, "Page two")],
        )
        expected_db = make_url(_TEST_POSTGRES_URL).database
        def publish_once():
            return publish_sqlite_to_postgresql(
                source_path,
                postgres_test_database,
                expected_database_name=expected_db,
            )

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _: publish_once(), range(2)))
            publish_once()
            document, _, _, pages = _read_published(postgres_test_database, source_url)
            assert document is not None
            assert sorted((page.page_number, page.text) for page in pages) == [
                (1, "Page one"), (2, "Page two")
            ]
            assert sum(result.documents_inserted for result in results) == 1
        finally:
            with postgres_test_database.transaction() as session:
                document = session.scalar(
                    select(CrawledDocument).where(CrawledDocument.normalized_url == source_url)
                )
                if document is not None:
                    session.delete(document)
                state = session.get(CrawlUrlState, source_url)
                if state is not None:
                    session.delete(state)
