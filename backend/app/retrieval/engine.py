"""Minimal local retrieval over the existing evidence chunk table."""

from __future__ import annotations

from pathlib import Path
import re

from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.models.chunks import DocumentChunk
from app.schemas.retrieval import RetrievedChunk


_WORD_RE = re.compile(r"\w+", flags=re.UNICODE)
BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


def _resolve_database_path(db_path: Path | str | None) -> Path:
    configured_path = get_settings().crawler_sqlite_path if db_path is None else db_path
    path = Path(configured_path)
    return path if path.is_absolute() else REPO_ROOT / path


def search_chunks(
    query: str,
    *,
    top_k: int = 5,
    db_path: Path | str | None = None,
) -> list[RetrievedChunk]:
    """Return up to top_k chunks containing every query term, in stable DB order.

    This is a simple case-insensitive term filter, not a relevance-ranking algorithm.
    The configured SQLite crawl database is used by default, matching the indexer.
    """
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")

    query_terms = set(_WORD_RE.findall(query.casefold()))
    if not query_terms:
        return []

    engine = create_sqlite_engine(_resolve_database_path(db_path))
    try:
        # create_all only adds missing tables; it does not replace existing data.
        init_db(engine)
        session_factory = create_session_factory(engine)
        with session_factory() as session:
            chunks = session.scalars(
                select(DocumentChunk).order_by(
                    DocumentChunk.document_id,
                    DocumentChunk.chunk_index,
                )
            ).all()

            results: list[RetrievedChunk] = []
            for chunk in chunks:
                chunk_terms = set(_WORD_RE.findall(chunk.text.casefold()))
                if not query_terms.issubset(chunk_terms):
                    continue
                results.append(
                    RetrievedChunk(
                        chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        chunk_index=chunk.chunk_index,
                        text=chunk.text,
                        source_url=chunk.source_url,
                        canonical_url=chunk.canonical_url,
                        title=chunk.title,
                        category=chunk.category,
                        section_heading=chunk.section_heading,
                        page_number=chunk.page_number,
                        content_sha256=chunk.content_sha256,
                        fetched_at=chunk.fetched_at,
                    )
                )
                if len(results) == top_k:
                    break
            return results
    finally:
        engine.dispose()
