"""Transactional indexing of extracted documents into evidence-preserving chunks."""

from __future__ import annotations

import argparse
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
from app.models.crawl import CrawledDocument  # noqa: E402
from app.schemas.crawl import IndexingSummary  # noqa: E402


def _resolve_repo_path(path_value: str | Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else REPO_ROOT / path


def run_indexing_pipeline(
    *,
    db_path: Path | str | None = None,
    chunk_target_tokens: int | None = None,
    chunk_max_tokens: int | None = None,
    chunk_overlap_tokens: int | None = None,
) -> IndexingSummary:
    """Index all stored documents atomically, replacing chunks when source hashes change."""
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

    engine = create_sqlite_engine(effective_db_path)
    try:
        init_db(engine)
        session_factory = create_session_factory(engine)

        documents_scanned = 0
        documents_indexed = 0
        documents_reindexed = 0
        documents_skipped_unchanged = 0
        documents_empty = 0
        chunks_created = 0
        chunks_deleted = 0

        with session_factory.begin() as session:
            documents = session.scalars(
                select(CrawledDocument)
                .options(selectinload(CrawledDocument.pages))
                .order_by(CrawledDocument.id)
            ).all()
            documents_scanned = len(documents)

            for document in documents:
                existing_chunks = session.scalars(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == document.id)
                    .order_by(DocumentChunk.chunk_index)
                ).all()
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
                        existing.source_url == chunk.source_url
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
                    session.add_all(
                        [
                            DocumentChunk(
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
                            for chunk in chunk_data
                        ]
                    )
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
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = run_indexing_pipeline(
        db_path=args.db_path,
        chunk_target_tokens=args.target_tokens,
        chunk_max_tokens=args.max_tokens,
        chunk_overlap_tokens=args.overlap_tokens,
    )
    print(f"SQLite DB: {summary.db_path}")
    print(
        "Indexing counts -> "
        f"scanned={summary.documents_scanned}, "
        f"indexed={summary.documents_indexed}, "
        f"reindexed={summary.documents_reindexed}, "
        f"unchanged={summary.documents_skipped_unchanged}, "
        f"empty={summary.documents_empty}"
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
