"""Transactional indexing of extracted documents into evidence-preserving chunks."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.database.session import create_session_factory, create_sqlite_engine, init_db  # noqa: E402
from app.ingestion.chunker import chunk_document  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import CrawlUrlState, CrawledDocument  # noqa: E402
from app.retrieval.embeddings import PassageEmbedder, create_local_embedder  # noqa: E402
from app.schemas.crawl import IndexingSummary  # noqa: E402


def _resolve_repo_path(path_value: str | Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else REPO_ROOT / path


def _embedding_is_current(chunk: DocumentChunk, embedder: PassageEmbedder) -> bool:
    if (
        chunk.embedding_model != embedder.model_id
        or chunk.embedding_dim != embedder.dimension
        or not chunk.embedding_json
    ):
        return False
    try:
        vector = json.loads(chunk.embedding_json)
        if (
            not isinstance(vector, list)
            or len(vector) != embedder.dimension
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in vector
            )
        ):
            return False
        norm = math.sqrt(sum(value * value for value in vector))
        return math.isfinite(norm) and math.isclose(norm, 1.0, rel_tol=1e-3, abs_tol=1e-3)
    except (OverflowError, TypeError, ValueError, json.JSONDecodeError):
        return False


def _persist_embedding(
    chunk: DocumentChunk, vector: list[float], embedder: PassageEmbedder
) -> None:
    if (
        len(vector) != embedder.dimension
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in vector
        )
    ):
        raise ValueError("Embedder returned a vector with invalid values or dimension")
    norm = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(norm) or not math.isclose(norm, 1.0, rel_tol=1e-3, abs_tol=1e-3):
        raise ValueError("Embedder returned a vector that is not L2-normalized")
    chunk.embedding_model = embedder.model_id
    chunk.embedding_dim = embedder.dimension
    chunk.embedding_json = json.dumps(vector, separators=(",", ":"), allow_nan=False)


def run_indexing_pipeline(
    *,
    db_path: Path | str | None = None,
    chunk_target_tokens: int | None = None,
    chunk_max_tokens: int | None = None,
    chunk_overlap_tokens: int | None = None,
    embedder: PassageEmbedder | None = None,
    exclude_urls: list[str] | None = None,
) -> IndexingSummary:
    """Index successful crawl documents, replacing chunks when source hashes change.

    CrawlUrlState.status is the authoritative eligibility field. Ineligible
    documents remain in the crawl store for audit history, but their chunks are
    removed so they cannot be returned by search.
    """
    settings = get_settings()
    effective_db_path = _resolve_repo_path(db_path or settings.crawler_sqlite_path)
    target_tokens = (
        settings.chunk_target_tokens
        if chunk_target_tokens is None
        else chunk_target_tokens
    )
    max_tokens = (
        settings.chunk_max_tokens
        if chunk_max_tokens is None
        else chunk_max_tokens
    )
    overlap_tokens = (
        settings.chunk_overlap_tokens
        if chunk_overlap_tokens is None
        else chunk_overlap_tokens
    )
    excluded_urls = set(exclude_urls or [])
    active_embedder = (
        embedder
        if embedder is not None
        else create_local_embedder(
            _resolve_repo_path(settings.embedding_model_path),
            model_id=settings.planned_embedding_model,
            dimension=settings.planned_embedding_dim,
            backend=settings.embedding_backend,
            onnx_model_path=_resolve_repo_path(settings.embedding_onnx_model_path),
            hf_api_token=settings.hf_api_token,
            hf_api_timeout_seconds=settings.hf_api_timeout_seconds,
        )
    )

    engine = create_sqlite_engine(effective_db_path)
    try:
        init_db(engine)
        session_factory = create_session_factory(engine)

        documents_scanned = 0
        documents_indexed = 0
        documents_reindexed = 0
        documents_skipped_unchanged = 0
        documents_empty = 0
        documents_excluded = 0
        chunks_created = 0
        chunks_deleted = 0

        with session_factory.begin() as session:
            documents = session.scalars(
                select(CrawledDocument)
                .options(
                    selectinload(CrawledDocument.pages),
                    selectinload(CrawledDocument.url_state),
                )
                .order_by(CrawledDocument.id)
            ).all()
            documents_scanned = len(documents)

            for document in documents:
                if (
                    document.source_url in excluded_urls
                    or document.canonical_url in excluded_urls
                ):
                    existing_chunk_count = session.scalar(
                        select(func.count())
                        .select_from(DocumentChunk)
                        .where(DocumentChunk.document_id == document.id)
                    ) or 0
                    if existing_chunk_count:
                        session.execute(
                            delete(DocumentChunk).where(
                                DocumentChunk.document_id == document.id
                            )
                        )
                        chunks_deleted += existing_chunk_count
                    documents_excluded += 1
                    continue

                existing_chunks = session.scalars(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == document.id)
                    .order_by(DocumentChunk.chunk_index)
                ).all()
                if document.url_state.status != "success":
                    if existing_chunks:
                        session.execute(
                            delete(DocumentChunk).where(
                                DocumentChunk.document_id == document.id
                            )
                        )
                        chunks_deleted += len(existing_chunks)
                    continue

                chunk_data = chunk_document(
                    document,
                    target_tokens=target_tokens,
                    max_tokens=max_tokens,
                    overlap_tokens=overlap_tokens,
                )

                if (
                    existing_chunks
                    and len(existing_chunks) == len(chunk_data)
                    and all(
                        existing.text == chunk.text
                        and existing.source_url == chunk.source_url
                        and existing.canonical_url == chunk.canonical_url
                        and existing.title == chunk.title
                        and existing.category == chunk.category
                        and existing.section_heading == chunk.section_heading
                        and existing.page_number == chunk.page_number
                        and existing.fetched_at == chunk.fetched_at
                        and existing.content_sha256 == chunk.content_sha256
                        and existing.chunk_hash == chunk.chunk_hash
                        and existing.chunk_index == chunk.chunk_index
                        for existing, chunk in zip(existing_chunks, chunk_data)
                    )
                ):
                    missing_embeddings = [
                        existing
                        for existing in existing_chunks
                        if not _embedding_is_current(existing, active_embedder)
                    ]
                    if missing_embeddings:
                        vectors = active_embedder.embed_passages(
                            [chunk.text for chunk in missing_embeddings]
                        )
                        if len(vectors) != len(missing_embeddings):
                            raise ValueError("Embedder returned an unexpected number of vectors")
                        for chunk, vector in zip(missing_embeddings, vectors):
                            _persist_embedding(chunk, vector, active_embedder)
                    documents_skipped_unchanged += 1
                    continue

                if not chunk_data:
                    documents_empty += 1

                if existing_chunks:
                    session.execute(
                        delete(DocumentChunk).where(
                            DocumentChunk.document_id == document.id
                        )
                    )
                    chunks_deleted += len(existing_chunks)

                if chunk_data:
                    reusable_by_text: dict[str, list[DocumentChunk]] = {}
                    for existing in existing_chunks:
                        if _embedding_is_current(existing, active_embedder):
                            reusable_by_text.setdefault(existing.text, []).append(existing)

                    reusable: dict[int, list[float]] = {}
                    missing_chunks = []
                    for chunk in chunk_data:
                        candidates = reusable_by_text.get(chunk.text)
                        if candidates:
                            existing = candidates.pop(0)
                            reusable[chunk.chunk_index] = json.loads(existing.embedding_json)
                        else:
                            missing_chunks.append(chunk)
                    new_vectors = active_embedder.embed_passages(
                        [chunk.text for chunk in missing_chunks]
                    )
                    if len(new_vectors) != len(missing_chunks):
                        raise ValueError("Embedder returned an unexpected number of vectors")
                    vectors_by_index = dict(reusable)
                    vectors_by_index.update(
                        {
                            chunk.chunk_index: vector
                            for chunk, vector in zip(missing_chunks, new_vectors)
                        }
                    )
                    new_chunks = []
                    for chunk in chunk_data:
                        indexed_chunk = DocumentChunk(
                            document_id=chunk.document_id,
                            chunk_index=chunk.chunk_index,
                            chunk_hash=chunk.chunk_hash,
                            text=chunk.text,
                            token_count=chunk.token_count,
                            char_count=chunk.char_count,
                            source_url=chunk.source_url,
                            canonical_url=chunk.canonical_url,
                            title=chunk.title,
                            category=chunk.category,
                            section_heading=chunk.section_heading,
                            page_number=chunk.page_number,
                            content_sha256=chunk.content_sha256,
                            fetched_at=chunk.fetched_at,
                        )
                        _persist_embedding(
                            indexed_chunk, vectors_by_index[chunk.chunk_index], active_embedder
                        )
                        new_chunks.append(indexed_chunk)
                    session.add_all(new_chunks)
                    chunks_created += len(chunk_data)
                    if existing_chunks:
                        documents_reindexed += 1
                    else:
                        documents_indexed += 1
                elif existing_chunks:
                    documents_reindexed += 1

            session.flush()
            total_chunks = session.scalar(
                select(func.count()).select_from(DocumentChunk)
            ) or 0

        return IndexingSummary(
            db_path=str(effective_db_path),
            documents_scanned=documents_scanned,
            documents_indexed=documents_indexed,
            documents_reindexed=documents_reindexed,
            documents_skipped_unchanged=documents_skipped_unchanged,
            documents_empty=documents_empty,
            documents_excluded=documents_excluded,
            chunks_created=chunks_created,
            chunks_deleted=chunks_deleted,
            total_chunks_in_db=total_chunks,
        )
    finally:
        engine.dispose()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Build evidence-preserving chunks from documents stored in SQLite."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=_resolve_repo_path(settings.crawler_sqlite_path),
        help="SQLite database containing crawled documents.",
    )
    parser.add_argument(
        "--target-tokens",
        type=int,
        default=settings.chunk_target_tokens,
        help="Preferred maximum chunk size in lexical tokens.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=settings.chunk_max_tokens,
        help="Hard maximum chunk size in lexical tokens.",
    )
    parser.add_argument(
        "--overlap-tokens",
        type=int,
        default=settings.chunk_overlap_tokens,
        help="Requested overlap in lexical tokens.",
    )
    parser.add_argument(
        "--exclude-url",
        action="append",
        default=None,
        help="Exact source or canonical URL to exclude from indexing; repeat to exclude more.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = run_indexing_pipeline(
        db_path=args.db_path,
        chunk_target_tokens=args.target_tokens,
        chunk_max_tokens=args.max_tokens,
        chunk_overlap_tokens=args.overlap_tokens,
        exclude_urls=args.exclude_url,
    )
    print(f"SQLite DB: {summary.db_path}")
    print(
        "Indexing counts -> "
        f"scanned={summary.documents_scanned}, "
        f"indexed={summary.documents_indexed}, "
        f"reindexed={summary.documents_reindexed}, "
        f"unchanged={summary.documents_skipped_unchanged}, "
        f"empty={summary.documents_empty}, "
        f"excluded={summary.documents_excluded}"
    )
    print(
        "Chunk counts -> "
        f"created={summary.chunks_created}, "
        f"deleted={summary.chunks_deleted}, "
        f"total={summary.total_chunks_in_db}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
