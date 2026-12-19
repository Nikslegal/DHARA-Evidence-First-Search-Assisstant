"""Offline tests for SQLite-backed admin embedding health metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import inspect
import pytest

from app.core.config import Settings
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.main import create_app
from app.models import CrawlUrlState, CrawledDocument, DocumentChunk
from app.models.admin_refresh import AdminRefreshHistoryBase, AdminRefreshRecord
from app.retrieval.embeddings import MODEL_ID, EXPECTED_DIMENSION


_NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
_ADMIN_TOKEN = "fixture-admin-secret"


def _settings(db_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        crawler_sqlite_path=str(db_path),
        admin_bearer_token=_ADMIN_TOKEN,
        planned_embedding_model=MODEL_ID,
        planned_embedding_dim=EXPECTED_DIMENSION,
    )


def _valid_embedding_json() -> str:
    return json.dumps([1.0, *([0.0] * (EXPECTED_DIMENSION - 1))])


def _add_document_chunk(
    session,
    *,
    slug: str,
    crawl_status: str,
    embedding_model: str | None,
    embedding_dim: int | None,
    embedding_json: str | None,
    chunk_hash_matches: bool = True,
) -> None:
    url = f"https://www.au.bank.in/{slug}"
    content_hash = f"{slug:0<64}"
    state = CrawlUrlState(
        normalized_url=url,
        original_url=url,
        category="html",
        sitemap_source="fixture",
        status=crawl_status,
    )
    document = CrawledDocument(
        normalized_url=url,
        source_url=url,
        final_url=url,
        canonical_url=url,
        category="html",
        content_type="text/html",
        title=slug,
        headings_json="[]",
        extracted_text=f"Fixture content for {slug}",
        extractor_used="test_fixture",
        word_count=4,
        content_sha256=content_hash,
        fetched_at=_NOW,
    )
    session.add_all((state, document))
    session.flush()
    session.add(
        DocumentChunk(
            document_id=document.id,
            chunk_index=0,
            chunk_hash=f"{slug:0<64}",
            text=f"Fixture content for {slug}",
            token_count=4,
            char_count=len(f"Fixture content for {slug}"),
            source_url=url,
            canonical_url=url,
            title=slug,
            category="html",
            content_sha256=(
                content_hash if chunk_hash_matches else f"{slug}-stale".ljust(64, "x")
            ),
            fetched_at=_NOW,
            embedding_model=embedding_model,
            embedding_dim=embedding_dim,
            embedding_json=embedding_json,
        )
    )


def _create_database(db_path: Path, *, with_rows: bool = True) -> None:
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    factory = create_session_factory(engine)
    try:
        if with_rows:
            with factory.begin() as session:
                _add_document_chunk(
                    session,
                    slug="valid",
                    crawl_status="success",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=_valid_embedding_json(),
                )
                _add_document_chunk(
                    session,
                    slug="missing",
                    crawl_status="success",
                    embedding_model=None,
                    embedding_dim=None,
                    embedding_json=None,
                )
                _add_document_chunk(
                    session,
                    slug="malformed",
                    crawl_status="success",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json="not-json",
                )
                _add_document_chunk(
                    session,
                    slug="wrong-model",
                    crawl_status="success",
                    embedding_model="fixture/other-model",
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=_valid_embedding_json(),
                )
                _add_document_chunk(
                    session,
                    slug="wrong-dimension",
                    crawl_status="success",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION - 1,
                    embedding_json=_valid_embedding_json(),
                )
                non_finite = json.dumps(
                    [float("nan"), *([0.0] * (EXPECTED_DIMENSION - 1))]
                )
                _add_document_chunk(
                    session,
                    slug="non-finite",
                    crawl_status="success",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=non_finite,
                )
                _add_document_chunk(
                    session,
                    slug="failed",
                    crawl_status="failed",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=_valid_embedding_json(),
                )
                _add_document_chunk(
                    session,
                    slug="skipped",
                    crawl_status="skipped",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=_valid_embedding_json(),
                )
                _add_document_chunk(
                    session,
                    slug="stale",
                    crawl_status="success",
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=_valid_embedding_json(),
                    chunk_hash_matches=False,
                )
    finally:
        engine.dispose()


def _admin_get(client: TestClient, endpoint: str):
    return client.get(
        endpoint,
        headers={"Authorization": f"Bearer {_ADMIN_TOKEN}"},
    )


def test_embedding_metrics_count_only_eligible_chunks_and_validate_vectors(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "embedding-metrics.sqlite3"
    _create_database(db_path)

    with TestClient(create_app(settings=_settings(db_path))) as client:
        response = _admin_get(client, "/api/admin/index/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["embedding_metrics_status"] == "available"
    assert body["configured_embedding_model"] == MODEL_ID
    assert body["configured_embedding_dimension"] == EXPECTED_DIMENSION
    assert body["embedding_model_version"] is None
    assert body["eligible_chunks"] == 6
    assert body["valid_embedded_chunks"] == 1
    assert body["missing_or_invalid_embeddings"] == 5
    assert body["embedding_coverage_percent"] == pytest.approx(100 / 6)
    assert body["observed_embedding_model_ids"] == ["fixture/other-model", MODEL_ID]
    assert body["observed_embedding_dimensions"] == [
        EXPECTED_DIMENSION - 1,
        EXPECTED_DIMENSION,
    ]


def test_zero_eligible_chunks_have_null_coverage(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "zero-eligible.sqlite3"
    _create_database(db_path, with_rows=False)

    with TestClient(create_app(settings=_settings(db_path))) as client:
        response = _admin_get(client, "/api/admin/index/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["eligible_chunks"] == 0
    assert body["valid_embedded_chunks"] == 0
    assert body["missing_or_invalid_embeddings"] == 0
    assert body["embedding_coverage_percent"] is None
    assert body["observed_embedding_model_ids"] == []
    assert body["observed_embedding_dimensions"] == []
    assert body["embedding_model_version"] is None


@pytest.mark.parametrize("existing_file", [False, True], ids=["missing-db", "missing-schema"])
def test_unavailable_sqlite_store_returns_null_metrics_without_creating_schema(
    tmp_path: Path,
    existing_file: bool,
) -> None:
    db_path = tmp_path / "unavailable.sqlite3"
    if existing_file:
        db_path.touch()

    with TestClient(create_app(settings=_settings(db_path))) as client:
        stats_response = _admin_get(client, "/api/admin/index/stats")
        health_response = _admin_get(client, "/api/admin/health")

    assert stats_response.status_code == 200
    stats = stats_response.json()
    assert stats["embedding_metrics_status"] == "unavailable"
    assert stats["eligible_chunks"] is None
    assert stats["valid_embedded_chunks"] is None
    assert stats["missing_or_invalid_embeddings"] is None
    assert stats["embedding_coverage_percent"] is None
    assert stats["observed_embedding_model_ids"] is None
    assert stats["observed_embedding_dimensions"] is None
    assert stats["embedding_model_version"] is None
    assert health_response.status_code == 200
    assert health_response.json()["sqlite_crawl_store"] == "unavailable"

    if not existing_file:
        assert not db_path.exists()
    else:
        engine = create_sqlite_engine(db_path)
        try:
            tables = set(inspect(engine).get_table_names())
        finally:
            engine.dispose()
        assert "crawl_urls" not in tables
        assert "document_chunks" not in tables


def test_last_successful_refresh_indexing_uses_persisted_stage_timestamp(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "refresh-index-history.sqlite3"
    _create_database(db_path, with_rows=False)
    engine = create_sqlite_engine(db_path)
    AdminRefreshHistoryBase.metadata.create_all(bind=engine)
    factory = create_session_factory(engine)
    started_at = _NOW.isoformat().replace("+00:00", "Z")
    index_completed = (_NOW + timedelta(minutes=4)).isoformat().replace("+00:00", "Z")
    job_completed = (_NOW + timedelta(minutes=6)).isoformat().replace("+00:00", "Z")
    stages = [
        {
            "name": "crawl",
            "status": "completed",
            "started_at": started_at,
            "completed_at": (_NOW + timedelta(minutes=2)).isoformat().replace("+00:00", "Z"),
            "counts": {},
            "failure_reason": None,
        },
        {
            "name": "index",
            "status": "completed",
            "started_at": (_NOW + timedelta(minutes=2)).isoformat().replace("+00:00", "Z"),
            "completed_at": index_completed,
            "counts": {"indexed": 1},
            "failure_reason": None,
        },
        {
            "name": "publish",
            "status": "skipped",
            "started_at": None,
            "completed_at": None,
            "counts": {},
            "failure_reason": None,
        },
        {
            "name": "validate",
            "status": "failed",
            "started_at": index_completed,
            "completed_at": job_completed,
            "counts": {},
            "failure_reason": "Fixture validation failure.",
        },
    ]
    try:
        with factory.begin() as session:
            session.add(
                AdminRefreshRecord(
                    job_id="refresh-index-record",
                    status="failed",
                    mode="resume",
                    publish_requested=False,
                    started_at=started_at,
                    completed_at=job_completed,
                    progress=100,
                    stages_json=json.dumps(stages),
                    failure_reason="Fixture validation failure.",
                )
            )
    finally:
        engine.dispose()

    with TestClient(create_app(settings=_settings(db_path))) as client:
        response = _admin_get(client, "/api/admin/overview")

    assert response.status_code == 200
    body = response.json()
    assert body["last_successful_refresh_indexing"].startswith(index_completed[:19])
    assert body["last_successful_indexing"] is None
