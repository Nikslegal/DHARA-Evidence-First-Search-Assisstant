"""Minimal local retrieval over the existing evidence chunk table."""

from __future__ import annotations

from pathlib import Path
import re

from sqlalchemy import Connection, text as sql_text

from app.database.session import create_sqlite_engine, init_db
from app.retrieval.database import resolve_database_path
from app.schemas.retrieval import BM25RetrievedChunk, RetrievedChunk


_WORD_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
_FTS_TABLE = "document_chunks_fts"
_FTS_INSERT_TRIGGER = "document_chunks_fts_insert"
_FTS_UPDATE_TRIGGER = "document_chunks_fts_update"
_FTS_DELETE_TRIGGER = "document_chunks_fts_delete"
def _initialize_fts(connection: Connection) -> None:
    """Create and backfill the external-content FTS index in the current transaction."""
    fts_exists = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (_FTS_TABLE,),
    ).scalar_one_or_none() is not None
    connection.exec_driver_sql(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {_FTS_TABLE} USING fts5("
        "text, content='document_chunks', content_rowid='id')"
    )
    connection.exec_driver_sql(
        f"""CREATE TRIGGER IF NOT EXISTS {_FTS_INSERT_TRIGGER}
        AFTER INSERT ON document_chunks BEGIN
          INSERT INTO {_FTS_TABLE}(rowid, text) VALUES (new.id, new.text);
        END"""
    )
    connection.exec_driver_sql(
        f"""CREATE TRIGGER IF NOT EXISTS {_FTS_UPDATE_TRIGGER}
        AFTER UPDATE ON document_chunks BEGIN
          INSERT INTO {_FTS_TABLE}({_FTS_TABLE}, rowid, text)
          VALUES ('delete', old.id, old.text);
          INSERT INTO {_FTS_TABLE}(rowid, text) VALUES (new.id, new.text);
        END"""
    )
    connection.exec_driver_sql(
        f"""CREATE TRIGGER IF NOT EXISTS {_FTS_DELETE_TRIGGER}
        AFTER DELETE ON document_chunks BEGIN
          INSERT INTO {_FTS_TABLE}({_FTS_TABLE}, rowid, text)
          VALUES ('delete', old.id, old.text);
        END"""
    )
    # First creation backfills legacy rows; the surrounding transaction also creates
    # triggers, so later chunk changes remain synchronized without per-query rebuilds.
    if not fts_exists:
        connection.exec_driver_sql(
            f"INSERT INTO {_FTS_TABLE}({_FTS_TABLE}) VALUES ('rebuild')"
        )


def search_chunks(
    query: str,
    *,
    top_k: int = 5,
    db_path: Path | str | None = None,
) -> list[RetrievedChunk]:
    """Return up to top_k chunks matching every query term, ranked with FTS5 BM25.

    The configured SQLite crawl database is used by default, matching the indexer.
    Query syntax is reduced to Unicode word tokens, so FTS operators and punctuation
    supplied by callers are treated as separators rather than query-language syntax.
    """
    scored_chunks = search_chunks_with_scores(query, top_k=top_k, db_path=db_path)
    return [
        RetrievedChunk.model_validate(chunk.model_dump(exclude={"bm25_score"}))
        for chunk in scored_chunks
    ]


def search_chunks_with_scores(
    query: str,
    *,
    top_k: int = 5,
    db_path: Path | str | None = None,
) -> list[BM25RetrievedChunk]:
    """Return BM25-ranked chunks and their original SQLite BM25 scores."""
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")

    query_terms = list(dict.fromkeys(_WORD_RE.findall(query)))
    if not query_terms:
        return []

    engine = create_sqlite_engine(resolve_database_path(db_path))
    try:
        init_db(engine)
        fts_query = " AND ".join(
            '"' + term.replace('"', '""') + '"' for term in query_terms
        )
        with engine.begin() as connection:
            _initialize_fts(connection)
            rows = connection.execute(
                sql_text(
                    f"""SELECT bm25({_FTS_TABLE}) AS bm25_score,
                               c.id AS chunk_id, c.document_id, c.chunk_index, c.text,
                               c.source_url, c.canonical_url, c.title, c.category,
                               c.section_heading, c.page_number, c.content_sha256,
                               c.fetched_at
                        FROM {_FTS_TABLE} AS f
                        JOIN document_chunks AS c ON c.id = f.rowid
                        WHERE {_FTS_TABLE} MATCH :query
                        ORDER BY bm25({_FTS_TABLE}) ASC,
                                 c.document_id ASC, c.chunk_index ASC
                        LIMIT :top_k"""
                ),
                {"query": fts_query, "top_k": top_k},
            ).mappings().all()
            return [BM25RetrievedChunk.model_validate(row) for row in rows]
    finally:
        engine.dispose()
