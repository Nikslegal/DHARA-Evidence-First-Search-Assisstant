"""PostgreSQL vector tests: offline SQL tests plus opt-in isolated integration.

Integration tests require DHARA_TEST_POSTGRES_URL to name a dedicated database
whose database name contains "test". They never use DATABASE_URL or reset a DB.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import sys
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError  # noqa: E402
from app.database.session import create_db_engine, create_session_factory  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import CrawlUrlState, CrawledDocument  # noqa: E402
from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID  # noqa: E402
from app.retrieval.vector_engine import (  # noqa: E402
    EmbeddingModelError,
    search_chunks_by_vector,
)


_TEST_DATABASE_URL = os.environ.get("DHARA_TEST_POSTGRES_URL")
_REQUIRES_POSTGRES = pytest.mark.skipif(
    not _TEST_DATABASE_URL,
    reason="set DHARA_TEST_POSTGRES_URL to enable isolated PostgreSQL vector tests",
)


def _vector(x: float = 0.0, y: float = 0.0) -> list[float]:
    values = [0.0] * EXPECTED_DIMENSION
    values[0] = x
    values[1] = y
    return values


class FakeQueryEmbedder:
    model_id = MODEL_ID
    dimension = EXPECTED_DIMENSION

    def __init__(self, vector: list[float] | None = None) -> None:
        self.vector = vector if vector is not None else _vector(1.0)
        self.queries: list[str] = []

    def embed_query(self, query: str) -> list[float] | None:
        self.queries.append(query)
        return self.vector


def _postgres_runtime() -> tuple[DatabaseRuntime, object]:
    """Build an unconnected PostgreSQL engine for SQL construction unit tests."""
    engine = create_db_engine(
        "postgresql+psycopg://fixture:never-print@example.invalid:5432/dhara_test"
    )
    return DatabaseRuntime(engine, create_session_factory(engine)), engine


def test_postgresql_dispatch_builds_parameterized_cosine_query_and_maps_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, engine = _postgres_runtime()
    now = datetime(2026, 1, 2, tzinfo=UTC)
    chunk = DocumentChunk(
        id=42,
        document_id=7,
        chunk_index=3,
        text="Synthetic PostgreSQL vector fixture.",
        source_url="https://fixture.invalid/vector-search",
        canonical_url="https://fixture.invalid/canonical-vector-search",
        title="Synthetic vector fixture",
        category="fixture",
        section_heading="Fixture section",
        page_number=2,
        content_sha256="a" * 64,
        fetched_at=now,
    )
    captured: dict[str, str] = {}

    class FakeResult:
        def all(self):
            return [(chunk, 0.125)]

    class FakeSession:
        def execute(self, statement):
            compiled = statement.compile(dialect=postgresql.dialect())
            captured["sql"] = str(compiled)
            captured["params"] = repr(compiled.params)
            return FakeResult()

    @contextmanager
    def fake_session():
        yield FakeSession()

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: fake_session())
    embedder = FakeQueryEmbedder()
    try:
        results = search_chunks_by_vector(
            "synthetic query", top_k=4, embedder=embedder, database=runtime
        )
    finally:
        engine.dispose()

    assert embedder.queries == ["synthetic query"]
    assert len(results) == 1
    assert results[0].similarity_score == pytest.approx(0.875)
    assert results[0].chunk_id == 42
    assert results[0].document_id == 7
    assert results[0].chunk_index == 3
    assert results[0].source_url == "https://fixture.invalid/vector-search"
    assert results[0].canonical_url == "https://fixture.invalid/canonical-vector-search"
    assert results[0].content_sha256 == "a" * 64
    assert "<=>" in captured["sql"]
    assert "embedding_vector IS NOT NULL" in captured["sql"]
    assert "embedding_model =" in captured["sql"]
    assert "embedding_dim =" in captured["sql"]
    assert "ORDER BY" in captured["sql"]
    assert "document_id ASC" in captured["sql"]
    assert "chunk_index ASC" in captured["sql"]
    assert "id ASC" in captured["sql"]
    assert "LIMIT" in captured["sql"]
    assert "synthetic query" not in captured["sql"]
    assert "embedding_vector_1" in captured["params"]


@pytest.mark.parametrize(
    "query_vector",
    [
        [1.0] * (EXPECTED_DIMENSION - 1),
        [True, *([0.0] * (EXPECTED_DIMENSION - 1))],
        [float("nan"), *([0.0] * (EXPECTED_DIMENSION - 1))],
        [float("inf"), *([0.0] * (EXPECTED_DIMENSION - 1))],
        [0.0] * EXPECTED_DIMENSION,
        [2.0, *([0.0] * (EXPECTED_DIMENSION - 1))],
    ],
)
def test_postgresql_rejects_invalid_query_vectors_before_database_access(
    query_vector: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, engine = _postgres_runtime()
    called = False

    @contextmanager
    def forbidden_session():
        nonlocal called
        called = True
        yield None

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: forbidden_session())
    try:
        with pytest.raises(EmbeddingModelError, match="Query embedder returned an invalid"):
            search_chunks_by_vector(
                "synthetic query",
                embedder=FakeQueryEmbedder(query_vector),
                database=runtime,
            )
        assert called is False
    finally:
        engine.dispose()


def test_postgresql_rejects_non_384_embedder_but_sqlite_dimension_remains_flexible() -> None:
    runtime, engine = _postgres_runtime()

    class ThreeDimensionalEmbedder:
        model_id = MODEL_ID
        dimension = 3

        def embed_query(self, query: str) -> list[float]:
            return [1.0, 0.0, 0.0]

    try:
        with pytest.raises(ValueError, match="requires 384-dimensional"):
            search_chunks_by_vector(
                "synthetic query", embedder=ThreeDimensionalEmbedder(), database=runtime
            )
    finally:
        engine.dispose()


def test_postgresql_query_failure_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, engine = _postgres_runtime()

    class FailedSession:
        def execute(self, _statement):
            raise OperationalError("SELECT", {}, RuntimeError("secret-password"))

    @contextmanager
    def failed_session():
        yield FailedSession()

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: failed_session())
    try:
        with pytest.raises(DatabaseUnavailableError) as error:
            search_chunks_by_vector(
                "synthetic query", embedder=FakeQueryEmbedder(), database=runtime
            )
        assert error.value.public_detail == "PostgreSQL vector retrieval could not complete."
        assert "secret-password" not in str(error.value)
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def postgres_test_database() -> DatabaseRuntime:
    """Upgrade and use only the explicitly isolated PostgreSQL test database."""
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
    get_settings.cache_clear()
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
    try:
        try:
            config = Config(str(BACKEND_DIR / "alembic.ini"))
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
def test_postgresql_vector_retrieval_filters_orders_and_preserves_result_fields(
    postgres_test_database: DatabaseRuntime,
) -> None:
    database = postgres_test_database
    marker = uuid4().hex
    source_url = f"https://fixture.invalid/vector-retrieval/{marker}"
    content_hash = hashlib.sha256(marker.encode()).hexdigest()
    now = datetime.now(UTC)
    document_id: int | None = None
    expected_ids: list[int] = []

    try:
        with database.transaction() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=source_url,
                    original_url=source_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="success",
                )
            )
            document = CrawledDocument(
                normalized_url=source_url,
                source_url=source_url,
                final_url=source_url,
                canonical_url=source_url,
                category="fixture",
                content_type="text/plain",
                title="Synthetic vector fixture; not bank content",
                headings_json="[]",
                extracted_text="Synthetic vectors for isolated retrieval tests.",
                extractor_used="test-fixture",
                word_count=6,
                content_sha256=content_hash,
                fetched_at=now,
            )
            session.add(document)
            session.flush()
            document_id = document.id

            fixture_rows = [
                # Correct model/dimension: exact match followed by deterministic ties.
                ("exact match", _vector(1.0), MODEL_ID, EXPECTED_DIMENSION),
                ("tie first", _vector(0.8, 0.6), MODEL_ID, EXPECTED_DIMENSION),
                ("tie second", _vector(0.8, 0.6), MODEL_ID, EXPECTED_DIMENSION),
                # Excluded by model, dimension, or null-vector filters.
                ("wrong model", _vector(1.0), "fixture/different-model", EXPECTED_DIMENSION),
                ("wrong dimension metadata", _vector(1.0), MODEL_ID, 3),
                ("null vector", None, MODEL_ID, EXPECTED_DIMENSION),
            ]
            for chunk_index, (text, vector, model_id, dimension) in enumerate(fixture_rows):
                chunk = DocumentChunk(
                    document_id=document.id,
                    chunk_index=chunk_index,
                    chunk_hash=hashlib.sha256(f"{marker}:{chunk_index}".encode()).hexdigest(),
                    text=f"Synthetic fixture: {text}",
                    token_count=3,
                    char_count=24,
                    source_url=source_url,
                    canonical_url=source_url,
                    title="Synthetic vector fixture; not bank content",
                    category="fixture",
                    section_heading="Synthetic fixture section",
                    page_number=None,
                    content_sha256=content_hash,
                    fetched_at=now,
                    embedding_model=model_id,
                    embedding_dim=dimension,
                    embedding_vector=vector,
                    embedding_json=None,
                )
                session.add(chunk)
                session.flush()
                if chunk_index < 3:
                    expected_ids.append(chunk.id)

        embedder = FakeQueryEmbedder()
        results = search_chunks_by_vector(
            "synthetic query", top_k=3, embedder=embedder, database=database
        )
        assert [result.chunk_id for result in results] == expected_ids
        assert [result.similarity_score for result in results] == pytest.approx(
            [1.0, 0.8, 0.8], abs=1e-6
        )
        assert all(result.document_id == document_id for result in results)
        assert [result.chunk_index for result in results] == [0, 1, 2]
        assert all(result.source_url == source_url for result in results)
        assert all(result.canonical_url == source_url for result in results)
        assert all(result.content_sha256 == content_hash for result in results)
        assert all(result.fetched_at.replace(tzinfo=UTC) == now for result in results)
        assert embedder.queries == ["synthetic query"]

        limited = search_chunks_by_vector(
            "synthetic query", top_k=2, embedder=embedder, database=database
        )
        assert [result.chunk_id for result in limited] == expected_ids[:2]
        assert len(limited) == 2
    finally:
        if document_id is not None:
            with database.transaction() as session:
                document = session.get(CrawledDocument, document_id)
                if document is not None:
                    session.delete(document)
                url_state = session.get(CrawlUrlState, source_url)
                if url_state is not None:
                    session.delete(url_state)
