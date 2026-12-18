"""Offline orchestration and Reciprocal Rank Fusion tests."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3

import pytest

from app.core.config import get_settings
from app.retrieval.hybrid_engine import HybridRetrievalError, search_chunks_hybrid
from app.schemas.retrieval import (
    BM25RetrievedChunk,
    HybridRetrievedChunk,
    VectorRetrievedChunk,
)
from app.retrieval.vector_engine import QueryEmbedder


def _base_fields(chunk_id: int, text: str | None = None, document_id: int = 17, canonical_url: str = "https://fixture.invalid/canonical-hybrid") -> dict:
    return {
        "chunk_id": chunk_id,
        "document_id": document_id,
        "chunk_index": chunk_id,
        "text": text or f"Synthetic fixture chunk {chunk_id}",
        "source_url": "https://fixture.invalid/hybrid",
        "canonical_url": canonical_url,
        "title": "Synthetic hybrid fixture",
        "category": "html",
        "section_heading": "Fixture heading",
        "page_number": None,
        "content_sha256": "a" * 64,
        "fetched_at": datetime(2026, 1, 2, 3, 4, 5),
    }


def _bm25(chunk_id: int, score: float, text: str | None = None, document_id: int = 17, canonical_url: str = "https://fixture.invalid/canonical-hybrid") -> BM25RetrievedChunk:
    return BM25RetrievedChunk(**_base_fields(chunk_id, text, document_id, canonical_url), bm25_score=score)


def _vector(chunk_id: int, score: float, text: str | None = None, document_id: int = 17, canonical_url: str = "https://fixture.invalid/canonical-hybrid") -> VectorRetrievedChunk:
    return VectorRetrievedChunk(**_base_fields(chunk_id, text, document_id, canonical_url), similarity_score=score)


class FakeEmbedder:
    model_id = "intfloat/multilingual-e5-small"
    dimension = 384


class FakeRetriever:
    def __init__(self, results=None, error: Exception | None = None) -> None:
        self.results = results or []
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, query: str, **kwargs):
        self.calls.append((query, kwargs))
        if self.error is not None:
            raise self.error
        return self.results


def test_rrf_combines_both_lists_and_keeps_original_scores_and_provenance(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "hybrid.db"
    sqlite3.connect(db_path).close()
    bm25 = FakeRetriever([
        _bm25(10, -0.75, document_id=10, canonical_url="https://fixture.invalid/canonical-10"),
        _bm25(20, -0.31, document_id=20, canonical_url="https://fixture.invalid/canonical-20"),
    ])
    vector = FakeRetriever([
        _vector(20, 0.91, document_id=20, canonical_url="https://fixture.invalid/canonical-20"),
        _vector(30, 0.72, document_id=30, canonical_url="https://fixture.invalid/canonical-30"),
    ])

    results = search_chunks_hybrid(
        "synthetic fixture query",
        top_k=5,
        rrf_k=10,
        db_path=db_path,
        bm25_retriever=bm25,
        vector_retriever=vector,
    )

    assert [item.chunk_id for item in results] == [20, 10, 30]
    assert results[0].bm25_rank == 2
    assert results[0].vector_rank == 1
    assert results[0].bm25_score == -0.31
    assert results[0].vector_score == 0.91
    assert results[0].rrf_score == pytest.approx(1 / 12 + 1 / 11)
    assert results[1].bm25_rank == 1 and results[1].vector_rank is None
    assert results[1].bm25_score == -0.75 and results[1].vector_score is None
    assert results[1].rrf_score == pytest.approx(1 / 11)
    assert results[2].bm25_rank is None and results[2].vector_rank == 2
    assert results[2].bm25_score is None and results[2].vector_score == 0.72
    assert results[2].rrf_score == pytest.approx(1 / 12)
    assert results[0].text == "Synthetic fixture chunk 20"
    assert results[0].document_id == 20
    assert results[0].source_url == "https://fixture.invalid/hybrid"
    assert results[0].canonical_url == "https://fixture.invalid/canonical-20"
    assert results[0].title == "Synthetic hybrid fixture"
    assert results[0].category == "html"
    assert results[0].section_heading == "Fixture heading"
    assert results[0].page_number is None
    assert results[0].content_sha256 == "a" * 64
    assert results[0].fetched_at == datetime(2026, 1, 2, 3, 4, 5)
    assert all(isinstance(result, HybridRetrievedChunk) for result in results)


def test_duplicate_ids_use_the_first_occurrence_in_each_retriever() -> None:
    bm25 = FakeRetriever(
        [_bm25(4, -0.1, "first lexical metadata"), _bm25(4, -0.9), _bm25(8, -0.5)]
    )
    vector = FakeRetriever([_vector(4, 0.95), _vector(4, 0.5)])

    results = search_chunks_hybrid(
        "query", rrf_k=60, bm25_retriever=bm25, vector_retriever=vector
    )

    first = next(result for result in results if result.chunk_id == 4)
    other = next(result for result in results if result.chunk_id == 8)
    assert len(results) == 2
    assert first.bm25_rank == 1
    assert first.vector_rank == 1
    assert first.bm25_score == -0.1
    assert first.vector_score == 0.95
    assert first.text == "first lexical metadata"
    assert other.bm25_rank == 3


def test_rrf_ties_sort_by_best_rank_then_chunk_id() -> None:
    bm25 = FakeRetriever([_bm25(8, -0.2)])
    vector = FakeRetriever([_vector(3, 0.9)])

    results = search_chunks_hybrid(
        "query", rrf_k=60, bm25_retriever=bm25, vector_retriever=vector
    )

    assert [result.chunk_id for result in results] == [3, 8]
    assert results[0].rrf_score == results[1].rrf_score


def test_hybrid_retrieval_applies_final_top_k_and_passes_candidate_limit() -> None:
    bm25 = FakeRetriever([_bm25(1, -0.1), _bm25(2, -0.2), _bm25(3, -0.3)])
    vector = FakeRetriever([_vector(3, 0.9), _vector(2, 0.8), _vector(1, 0.7)])

    results = search_chunks_hybrid(
        "query", top_k=2, bm25_retriever=bm25, vector_retriever=vector
    )

    assert len(results) == 2
    assert bm25.calls[0][1]["top_k"] == 8
    assert vector.calls[0][1]["top_k"] == 8


def test_document_diversity_caps_results_and_fills_top_k_in_rrf_order() -> None:
    bm25 = FakeRetriever([
        _bm25(1, -0.1, document_id=1, canonical_url="https://x/1"),
        _bm25(2, -0.2, document_id=1, canonical_url="https://x/1"),
        _bm25(3, -0.3, document_id=1, canonical_url="https://x/1"),
        _bm25(4, -0.4, document_id=2, canonical_url="https://x/2"),
        _bm25(5, -0.5, document_id=3, canonical_url="https://x/3"),
    ])
    vector = FakeRetriever()
    results = search_chunks_hybrid("query", top_k=4, max_chunks_per_document=2,
                                   bm25_retriever=bm25, vector_retriever=vector)
    assert [r.chunk_id for r in results] == [1, 2, 4, 5]
    assert [r.rrf_score for r in results] == sorted((r.rrf_score for r in results), reverse=True)
    assert len(results) == 4


def test_document_diversity_merges_duplicate_canonical_urls_and_limit_one() -> None:
    bm25 = FakeRetriever([
        _bm25(1, -0.1, document_id=1, canonical_url="https://x/shared"),
        _bm25(2, -0.2, document_id=2, canonical_url="https://x/shared"),
        _bm25(3, -0.3, document_id=3, canonical_url="https://x/other"),
    ])
    results = search_chunks_hybrid("query", top_k=3, max_chunks_per_document=1,
                                   bm25_retriever=bm25, vector_retriever=FakeRetriever())
    assert [r.chunk_id for r in results] == [1, 3]


def test_document_diversity_returns_fewer_only_when_candidates_are_insufficient() -> None:
    results = search_chunks_hybrid("query", top_k=3,
        bm25_retriever=FakeRetriever([_bm25(1, -0.1, document_id=1), _bm25(2, -0.2, document_id=1)]),
        vector_retriever=FakeRetriever())
    assert [r.chunk_id for r in results] == [1, 2]


def test_empty_query_returns_empty_after_argument_validation() -> None:
    bm25 = FakeRetriever([_bm25(1, -0.1)])
    vector = FakeRetriever([_vector(1, 0.9)])

    assert search_chunks_hybrid(
        " \n ", bm25_retriever=bm25, vector_retriever=vector
    ) == []
    assert bm25.calls == [] and vector.calls == []
    with pytest.raises(ValueError, match="top_k must be a positive integer"):
        search_chunks_hybrid(" ", top_k=0, bm25_retriever=bm25, vector_retriever=vector)


def test_both_empty_and_one_sided_retriever_results_are_valid() -> None:
    empty_bm25 = FakeRetriever()
    empty_vector = FakeRetriever()
    assert search_chunks_hybrid(
        "query", bm25_retriever=empty_bm25, vector_retriever=empty_vector
    ) == []

    lexical_only = search_chunks_hybrid(
        "query",
        bm25_retriever=FakeRetriever([_bm25(1, -0.5)]),
        vector_retriever=FakeRetriever(),
    )
    vector_only = search_chunks_hybrid(
        "query",
        bm25_retriever=FakeRetriever(),
        vector_retriever=FakeRetriever([_vector(2, 0.8)]),
    )
    assert [(item.chunk_id, item.bm25_rank, item.vector_rank) for item in lexical_only] == [
        (1, 1, None)
    ]
    assert [(item.chunk_id, item.bm25_rank, item.vector_rank) for item in vector_only] == [
        (2, None, 1)
    ]


@pytest.mark.parametrize("top_k", [0, -1, True, 1.5])
def test_hybrid_retrieval_rejects_invalid_top_k(top_k) -> None:
    with pytest.raises(ValueError, match="top_k must be a positive integer"):
        search_chunks_hybrid("query", top_k=top_k)


@pytest.mark.parametrize("rrf_k", [0, -1, True, 1.5])
def test_hybrid_retrieval_rejects_invalid_rrf_k(rrf_k) -> None:
    with pytest.raises(ValueError, match="rrf_k must be a positive integer"):
        search_chunks_hybrid("query", rrf_k=rrf_k)


def test_hybrid_retrieval_rejects_non_string_query() -> None:
    with pytest.raises(TypeError, match="query must be a string"):
        search_chunks_hybrid(None)  # type: ignore[arg-type]


def test_retriever_failures_are_attributed_chained_and_vector_is_logged(caplog) -> None:
    bm25_failure = RuntimeError("synthetic BM25 failure")
    with pytest.raises(HybridRetrievalError, match="BM25 retrieval failed") as exc_info:
        search_chunks_hybrid("query", bm25_retriever=FakeRetriever(error=bm25_failure))
    assert exc_info.value.retriever == "BM25"
    assert exc_info.value.__cause__ is bm25_failure

    vector_failure = RuntimeError("synthetic vector failure")
    with pytest.raises(HybridRetrievalError, match="Vector retrieval failed") as exc_info:
        search_chunks_hybrid(
            "query",
            bm25_retriever=FakeRetriever(),
            vector_retriever=FakeRetriever(error=vector_failure),
        )
    assert exc_info.value.retriever == "Vector"
    assert exc_info.value.__cause__ is vector_failure
    assert "retriever=Vector" in caplog.text


def test_both_retrievers_receive_the_same_resolved_absolute_database_path(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "same-db.db"
    sqlite3.connect(db_path).close()
    bm25 = FakeRetriever()
    vector = FakeRetriever()

    search_chunks_hybrid(
        "query", db_path=db_path, bm25_retriever=bm25, vector_retriever=vector
    )

    bm25_path = bm25.calls[0][1]["db_path"]
    vector_path = vector.calls[0][1]["db_path"]
    assert bm25_path == vector_path == db_path.resolve()
    assert bm25_path.is_absolute()
    assert bm25.calls[0][0] == vector.calls[0][0] == "query"


def test_injected_embedder_must_match_configured_model(
) -> None:
    settings = get_settings()
    incompatible = FakeEmbedder()
    incompatible.model_id = "different/model"
    bm25 = FakeRetriever()
    vector = FakeRetriever()

    with pytest.raises(ValueError, match="model_id does not match"):
        search_chunks_hybrid(
            "query",
            embedder=incompatible,
            bm25_retriever=bm25,
            vector_retriever=vector,
        )
    assert bm25.calls == [] and vector.calls == []
    assert settings.planned_embedding_model == "intfloat/multilingual-e5-small"


def test_injected_embedder_must_match_configured_dimension() -> None:
    incompatible = FakeEmbedder()
    incompatible.dimension = 12

    with pytest.raises(ValueError, match="dimension does not match"):
        search_chunks_hybrid("query", embedder=incompatible)
