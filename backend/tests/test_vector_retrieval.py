"""Offline tests for vector similarity retrieval using temporary SQLite fixtures."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import create_session_factory, create_sqlite_engine, init_db  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import CrawlUrlState, CrawledDocument  # noqa: E402
from app.retrieval.database import REPO_ROOT, resolve_database_path  # noqa: E402
from app.retrieval.embeddings import EmbeddingModelError, MODEL_ID  # noqa: E402
from app.retrieval.vector_engine import search_chunks_by_vector  # noqa: E402


class FakeQueryEmbedder:
    model_id = MODEL_ID
    dimension = 3

    def __init__(self, vector: list[float] | None = None) -> None:
        self.vector = vector if vector is not None else [1.0, 0.0, 0.0]
        self.queries: list[str] = []

    def embed_query(self, query: str) -> list[float] | None:
        self.queries.append(query)
        return self.vector


def _seed_chunks(
    db_path: Path,
    entries: list[tuple[str, list[float] | str | None, str | None, int | None]],
) -> list[int]:
    fetched_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    source_url = "https://fixture.invalid/vector-retrieval"
    content_hash = hashlib.sha256(b"synthetic vector fixture").hexdigest()
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        session.add(
            CrawlUrlState(
                normalized_url=source_url,
                original_url=source_url,
                category="html",
                sitemap_source="offline-vector-fixture",
                status="success",
            )
        )
        document = CrawledDocument(
            normalized_url=source_url,
            source_url=source_url,
            final_url=source_url,
            canonical_url="https://fixture.invalid/canonical-vector",
            category="html",
            content_type="text/html",
            title="Synthetic vector fixture",
            headings_json="[]",
            extracted_text="Synthetic fixture only; no bank content.",
            extractor_used="offline-test",
            word_count=6,
            page_count=None,
            content_sha256=content_hash,
            fetched_at=fetched_at,
        )
        session.add(document)
        session.flush()
        chunks = []
        for index, (text, vector, model_id, dimension) in enumerate(entries):
            if isinstance(vector, list):
                serialized_vector = json.dumps(vector, allow_nan=True)
            else:
                serialized_vector = vector
            chunk = DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                chunk_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                text=text,
                token_count=len(text.split()),
                char_count=len(text),
                source_url=source_url,
                canonical_url="https://fixture.invalid/canonical-vector",
                title="Synthetic vector fixture",
                category="html",
                section_heading="Synthetic fixture section",
                page_number=None,
                content_sha256=content_hash,
                fetched_at=fetched_at,
                embedding_model=model_id,
                embedding_dim=dimension,
                embedding_json=serialized_vector,
            )
            chunks.append(chunk)
        session.add_all(chunks)
        session.flush()
        chunk_ids = [chunk.id for chunk in chunks]
    engine.dispose()
    return chunk_ids


def test_vector_search_ranks_by_cosine_and_preserves_provenance(tmp_path: Path) -> None:
    db_path = tmp_path / "vector-ranking.db"
    chunk_ids = _seed_chunks(
        db_path,
        [
            ("Best synthetic match", [1.0, 0.0, 0.0], MODEL_ID, 3),
            ("First tied match", [0.8, 0.6, 0.0], MODEL_ID, 3),
            ("Second tied match", [0.8, 0.6, 0.0], MODEL_ID, 3),
            ("Orthogonal match", [0.0, 1.0, 0.0], MODEL_ID, 3),
            ("Opposite match", [-1.0, 0.0, 0.0], MODEL_ID, 3),
        ],
    )
    embedder = FakeQueryEmbedder()

    results = search_chunks_by_vector("synthetic query", top_k=3, db_path=db_path, embedder=embedder)

    assert [result.text for result in results] == [
        "Best synthetic match",
        "First tied match",
        "Second tied match",
    ]
    assert [result.chunk_id for result in results] == chunk_ids[:3]
    assert [result.similarity_score for result in results] == pytest.approx([1.0, 0.8, 0.8])
    first = results[0]
    assert first.document_id > 0
    assert first.chunk_index == 0
    assert first.source_url == "https://fixture.invalid/vector-retrieval"
    assert first.canonical_url == "https://fixture.invalid/canonical-vector"
    assert first.title == "Synthetic vector fixture"
    assert first.category == "html"
    assert first.section_heading == "Synthetic fixture section"
    assert first.page_number is None
    assert first.content_sha256 == hashlib.sha256(b"synthetic vector fixture").hexdigest()
    assert first.fetched_at == datetime(2026, 1, 2, 3, 4, 5)
    assert embedder.queries == ["synthetic query"]


def test_vector_search_empty_query_skips_embedding(tmp_path: Path) -> None:
    embedder = FakeQueryEmbedder()
    assert search_chunks_by_vector(" \n ", db_path=tmp_path / "empty-query.db", embedder=embedder) == []
    assert embedder.queries == []


def test_vector_search_empty_database_returns_no_results_without_embedding(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "empty-db.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    engine.dispose()
    embedder = FakeQueryEmbedder()

    assert search_chunks_by_vector("synthetic query", db_path=db_path, embedder=embedder) == []
    assert embedder.queries == []


@pytest.mark.parametrize(
    ("vector", "model_id", "dimension"),
    [
        (None, MODEL_ID, 3),
        ("not-json", MODEL_ID, 3),
        ([float("nan"), 0.0, 0.0], MODEL_ID, 3),
        ([float("inf"), 0.0, 0.0], MODEL_ID, 3),
        ([0.0, 0.0], MODEL_ID, 3),
        ([0.0, 0.0, 0.0], MODEL_ID, 3),
        ([2.0, 0.0, 0.0], MODEL_ID, 3),
        ([1.0, 0.0, 0.0], "different/model", 3),
        ([1.0, 0.0, 0.0], MODEL_ID, 2),
    ],
)
def test_vector_search_skips_invalid_or_incompatible_stored_vectors(
    vector: list[float] | str | None,
    model_id: str | None,
    dimension: int | None,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "invalid-vectors.db"
    _seed_chunks(
        db_path,
        [
            ("Invalid candidate", vector, model_id, dimension),
            ("Valid candidate", [1.0, 0.0, 0.0], MODEL_ID, 3),
        ],
    )

    results = search_chunks_by_vector("synthetic query", db_path=db_path, embedder=FakeQueryEmbedder())

    assert [result.text for result in results] == ["Valid candidate"]


@pytest.mark.parametrize(
    "query_vector",
    [
        [2.0, 0.0, 0.0],
        [float("nan"), 0.0, 0.0],
        [0.0, 0.0],
        [0.0, 0.0, 0.0],
    ],
)
def test_vector_search_rejects_invalid_query_vectors(
    query_vector: list[float], tmp_path: Path
) -> None:
    db_path = tmp_path / "invalid-query-vector.db"
    _seed_chunks(db_path, [("Valid candidate", [1.0, 0.0, 0.0], MODEL_ID, 3)])

    with pytest.raises(EmbeddingModelError, match="Query embedder returned an invalid"):
        search_chunks_by_vector(
            "synthetic query",
            db_path=db_path,
            embedder=FakeQueryEmbedder(query_vector),
        )


@pytest.mark.parametrize("top_k", [0, -1, True, 1.5])
def test_vector_search_rejects_invalid_top_k(top_k: int, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="top_k must be a positive integer"):
        search_chunks_by_vector("query", top_k=top_k, db_path=tmp_path / "invalid-top-k.db")


def test_vector_search_rejects_non_string_query(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="query must be a string"):
        search_chunks_by_vector(None, db_path=tmp_path / "invalid-query.db")  # type: ignore[arg-type]


def test_shared_database_path_resolution_preserves_repository_relative_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.retrieval.database.get_settings",
        lambda: SimpleNamespace(crawler_sqlite_path="data/crawl/dhara_crawl.db"),
    )

    assert resolve_database_path() == REPO_ROOT / "data/crawl/dhara_crawl.db"
    assert resolve_database_path("fixture/test.db") == REPO_ROOT / "fixture/test.db"
    assert resolve_database_path(tmp_path / "absolute.db") == tmp_path / "absolute.db"
