"""Opt-in, isolated PostgreSQL integration tests for vector backfill.

Only DHARA_TEST_POSTGRES_URL is used. The fixture requires the existing dedicated
dhara_phase2c2_test database and cleans up rows created by each test individually.
"""

from __future__ import annotations

from datetime import UTC, datetime
from collections.abc import Callable, Iterator
import hashlib
import json
import os
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_db_engine, create_session_factory
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument
from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID
from app.retrieval import vector_backfill as backfill_module
from app.retrieval.vector_backfill import backfill_embedding_vectors


_TEST_DATABASE_URL = os.environ.get("DHARA_TEST_POSTGRES_URL")
_REQUIRES_POSTGRES = pytest.mark.skipif(
    not _TEST_DATABASE_URL,
    reason="set DHARA_TEST_POSTGRES_URL to enable isolated PostgreSQL backfill tests",
)


def _unit_vector(first: float = 1.0) -> list[float]:
    return [first, *([0.0] * (EXPECTED_DIMENSION - 1))]


@pytest.fixture(scope="module")
def postgres_test_database() -> DatabaseRuntime:
    """Connect only to the named dedicated test DB; never run migrations here."""
    assert _TEST_DATABASE_URL is not None
    url = make_url(_TEST_DATABASE_URL)
    if url.get_backend_name() != "postgresql":
        pytest.fail("DHARA_TEST_POSTGRES_URL must use PostgreSQL")
    if (url.database or "").lower() != "dhara_phase2c2_test":
        pytest.fail("DHARA_TEST_POSTGRES_URL must name dhara_phase2c2_test")

    engine = create_db_engine(_TEST_DATABASE_URL)
    try:
        if engine.dialect.name != "postgresql":
            pytest.fail("PostgreSQL backfill tests require PostgreSQL")
        # Prove the expected migrated schema and extension before any fixture write.
        inspector = inspect(engine)
        if not inspector.has_table("document_chunks") or not inspector.has_table(
            "crawled_documents"
        ):
            pytest.fail("Dedicated test database is missing the migrated DHARA schema")
        with engine.connect() as connection:
            vector_extension = connection.exec_driver_sql(
                "SELECT 1 FROM pg_extension WHERE extname = 'vector'"
            ).scalar_one_or_none()
        if vector_extension != 1:
            pytest.fail("Dedicated test database does not have pgvector enabled")
        yield DatabaseRuntime(engine, create_session_factory(engine))
    finally:
        engine.dispose()


@pytest.fixture
def fixture_factory(
    postgres_test_database: DatabaseRuntime,
) -> Iterator[Callable[[list[dict[str, object]]], list[int]]]:
    """Create uniquely marked synthetic rows and remove only those rows."""
    created: list[tuple[int, str]] = []

    def create(rows: list[dict[str, object]]) -> list[int]:
        marker = uuid4().hex
        source_url = f"https://fixture.invalid/vector-backfill/{marker}"
        now = datetime.now(UTC)
        content_hash = hashlib.sha256(marker.encode()).hexdigest()
        ids: list[int] = []
        with postgres_test_database.transaction() as session:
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
                title="Synthetic backfill fixture; not bank content",
                headings_json="[]",
                extracted_text="Synthetic fixture content for isolated tests.",
                extractor_used="test-fixture",
                word_count=7,
                content_sha256=content_hash,
                fetched_at=now,
            )
            session.add(document)
            session.flush()
            for index, values in enumerate(rows):
                chunk = DocumentChunk(
                    document_id=document.id,
                    chunk_index=index,
                    chunk_hash=hashlib.sha256(f"{marker}:{index}".encode()).hexdigest(),
                    text=f"Synthetic fixture chunk {index}; not bank content.",
                    token_count=6,
                    char_count=48,
                    source_url=source_url,
                    canonical_url=source_url,
                    title="Synthetic backfill fixture; not bank content",
                    category="fixture",
                    section_heading="Synthetic fixture",
                    content_sha256=content_hash,
                    fetched_at=now,
                    embedding_model=values.get("model", MODEL_ID),
                    embedding_dim=values.get("dimension", EXPECTED_DIMENSION),
                    embedding_json=values.get("raw", json.dumps(_unit_vector())),
                    embedding_vector=values.get("vector"),
                )
                session.add(chunk)
                session.flush()
                ids.append(chunk.id)
            created.append((document.id, source_url))
        return ids

    yield create

    with postgres_test_database.transaction() as session:
        for document_id, source_url in created:
            document = session.get(CrawledDocument, document_id)
            if document is not None:
                session.delete(document)
            url_state = session.get(CrawlUrlState, source_url)
            if url_state is not None:
                session.delete(url_state)


def _read_chunks(database: DatabaseRuntime, ids: list[int]) -> list[DocumentChunk]:
    with database.session() as session:
        return list(
            session.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.id.in_(ids))
                .order_by(DocumentChunk.id)
            ).all()
        )


@_REQUIRES_POSTGRES
def test_postgresql_backfill_binds_reads_vector_and_preserves_json(
    postgres_test_database: DatabaseRuntime, fixture_factory
) -> None:
    ids = fixture_factory([{}])
    before_json = _read_chunks(postgres_test_database, ids)[0].embedding_json

    summary = backfill_embedding_vectors(postgres_test_database, batch_size=1)
    chunk = _read_chunks(postgres_test_database, ids)[0]

    assert summary.scanned == 1 and summary.updated == 1 and summary.skipped == 0
    assert chunk.embedding_vector == pytest.approx(_unit_vector())
    assert chunk.embedding_json == before_json


@_REQUIRES_POSTGRES
def test_postgresql_backfill_reports_invalid_candidates_without_changing_json(
    postgres_test_database: DatabaseRuntime, fixture_factory
) -> None:
    invalid_rows = [
        {"model": "fixture/wrong-model"},
        {"dimension": 3},
        {"raw": "not-json"},
        {"raw": json.dumps(["1", *([0.0] * (EXPECTED_DIMENSION - 1))])},
        {"raw": "[NaN," + ",".join(["0"] * (EXPECTED_DIMENSION - 1)) + "]"},
        {"raw": "[Infinity," + ",".join(["0"] * (EXPECTED_DIMENSION - 1)) + "]"},
        {"raw": json.dumps([0.0] * EXPECTED_DIMENSION)},
        {"raw": json.dumps(_unit_vector(2.0))},
    ]
    ids = fixture_factory(invalid_rows)
    before = [chunk.embedding_json for chunk in _read_chunks(postgres_test_database, ids)]

    summary = backfill_embedding_vectors(postgres_test_database, batch_size=3)
    after = _read_chunks(postgres_test_database, ids)

    assert summary.scanned == len(invalid_rows)
    assert summary.updated == 0
    assert summary.skipped == len(invalid_rows)
    assert summary.skip_reasons == {
        "malformed_json": 1,
        "non_finite_value": 2,
        "non_numeric_value": 1,
        "not_normalized": 1,
        "wrong_metadata_dimension": 1,
        "wrong_model": 1,
        "zero_norm": 1,
    }
    assert [chunk.embedding_json for chunk in after] == before
    assert all(chunk.embedding_vector is None for chunk in after)


@_REQUIRES_POSTGRES
def test_postgresql_backfill_does_not_overwrite_existing_vectors_and_is_idempotent(
    postgres_test_database: DatabaseRuntime, fixture_factory
) -> None:
    existing = _unit_vector(0.0)
    existing[1] = 1.0
    ids = fixture_factory([{"vector": existing}])

    first = backfill_embedding_vectors(postgres_test_database)
    second = backfill_embedding_vectors(postgres_test_database)
    chunk = _read_chunks(postgres_test_database, ids)[0]

    assert first.scanned == 0 and first.updated == 0
    assert second.scanned == 0 and second.updated == 0
    assert chunk.embedding_vector == pytest.approx(existing)


@_REQUIRES_POSTGRES
def test_postgresql_backfill_processes_multiple_bounded_batches(
    postgres_test_database: DatabaseRuntime, fixture_factory
) -> None:
    ids = fixture_factory([{} for _ in range(5)])

    summary = backfill_embedding_vectors(postgres_test_database, batch_size=2)

    assert summary.scanned == 5 and summary.updated == 5 and summary.skipped == 0
    assert all(
        chunk.embedding_vector == pytest.approx(_unit_vector())
        for chunk in _read_chunks(postgres_test_database, ids)
    )


@_REQUIRES_POSTGRES
def test_postgresql_later_batch_failure_rolls_back_only_that_batch(
    postgres_test_database: DatabaseRuntime,
    fixture_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = fixture_factory([{}, {}])
    original_validate = backfill_module._validate_embedding_json
    seen = 0

    def fail_second(*args, **kwargs):
        nonlocal seen
        seen += 1
        if seen == 2:
            raise SQLAlchemyError("synthetic second-batch failure")
        return original_validate(*args, **kwargs)

    monkeypatch.setattr(backfill_module, "_validate_embedding_json", fail_second)
    with pytest.raises(DatabaseUnavailableError):
        backfill_embedding_vectors(postgres_test_database, batch_size=1)
    monkeypatch.setattr(backfill_module, "_validate_embedding_json", original_validate)

    first, second = _read_chunks(postgres_test_database, ids)
    assert first.embedding_vector == pytest.approx(_unit_vector())
    assert second.embedding_vector is None


@pytest.mark.parametrize(
    ("outcome", "expected_reason"),
    [
        ("populated", "already_populated"),
        ("deleted", "row_missing"),
        ("json_changed", "source_changed"),
        ("metadata_changed", "source_changed"),
    ],
)
@_REQUIRES_POSTGRES
def test_postgresql_backfill_detects_concurrent_row_changes(
    postgres_test_database: DatabaseRuntime,
    fixture_factory,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    expected_reason: str,
) -> None:
    ids = fixture_factory([{}])
    original_validate = backfill_module._validate_embedding_json
    writer_ran = False

    def validate_then_concurrent_write(*args, **kwargs):
        nonlocal writer_ran
        if not writer_ran:
            writer_ran = True
            with postgres_test_database.transaction() as session:
                chunk = session.get(DocumentChunk, ids[0])
                assert chunk is not None
                if outcome == "populated":
                    populated = _unit_vector(0.0)
                    populated[1] = 1.0
                    chunk.embedding_vector = populated
                elif outcome == "deleted":
                    session.delete(chunk)
                elif outcome == "json_changed":
                    # Deliberately change the source representation while retaining
                    # a valid normalized vector.
                    chunk.embedding_json = json.dumps(
                        [1.0, *([0.0] * (EXPECTED_DIMENSION - 1))],
                        separators=(",", ":"),
                    )
                else:
                    chunk.embedding_model = "fixture/changed-model"
        return original_validate(*args, **kwargs)

    monkeypatch.setattr(
        backfill_module,
        "_validate_embedding_json",
        validate_then_concurrent_write,
    )
    summary = backfill_embedding_vectors(postgres_test_database, batch_size=1)
    assert summary.scanned == 1
    assert summary.updated == 0
    assert summary.skipped == 1
    assert summary.skip_reasons == {expected_reason: 1}

    if outcome == "populated":
        chunk = _read_chunks(postgres_test_database, ids)[0]
        assert chunk.embedding_vector[1] == pytest.approx(1.0)
    elif outcome in {"json_changed", "metadata_changed"}:
        assert _read_chunks(postgres_test_database, ids)[0].embedding_vector is None
