"""Minimal local retrieval over the existing evidence chunk table."""

from __future__ import annotations

from pathlib import Path
import re
import unicodedata

from sqlalchemy import Connection, text as sql_text
from sqlalchemy.exc import SQLAlchemyError

from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_sqlite_engine, init_db
from app.retrieval.database import resolve_database_path
from app.schemas.retrieval import (
    BM25RetrievedChunk,
    PostgreSQLLexicalRetrievedChunk,
    RetrievedChunk,
)


_WORD_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
# Limited to high-frequency English function words and generic AU Bank brand
# tokens. Product and intent terms (for example, eligibility and savings) remain.
_POSTGRESQL_ENGLISH_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "has", "have", "how", "i", "in", "is", "it", "of", "on", "or",
    "that", "the", "this", "to", "what", "when", "where", "which",
    "who", "why", "with", "you", "your", "au", "bank",
})
_FTS_TABLE = "document_chunks_fts"
_FTS_INSERT_TRIGGER = "document_chunks_fts_insert"
_FTS_UPDATE_TRIGGER = "document_chunks_fts_update"
_FTS_DELETE_TRIGGER = "document_chunks_fts_delete"


class LexicalRetrievalError(RuntimeError):
    """Raised when configured lexical retrieval cannot complete safely."""


def _postgresql_query_terms(query: str) -> list[str]:
    r"""Split PostgreSQL query text while keeping Unicode marks attached.

    This intentionally does not replace ``_WORD_RE`` in the SQLite FTS5 path.
    PostgreSQL's text-search parser treats dependent marks and virama as parts of
    Devanagari tokens, while Python's ``\w`` class excludes those marks.
    """
    terms: list[str] = []
    current: list[str] = []

    def finish_term() -> None:
        if current:
            terms.append("".join(current))
            current.clear()

    for character in query:
        category = unicodedata.category(character)
        if character.isalnum():
            current.append(character)
        elif current and category.startswith("M"):
            # Mn/Mc/Me include dependent vowel signs, virama, and other marks.
            current.append(character)
        elif current and character in {"\u200c", "\u200d"}:
            # Preserve optional join controls used in Indic conjunct spellings.
            current.append(character)
        else:
            finish_term()
    finish_term()
    # Filter only when every token is ASCII English; mixed-script queries keep
    # their original token set so English stopwords cannot alter multilingual input.
    if terms and all(term.isascii() and term.isalpha() for term in terms):
        terms = [term for term in terms if term.casefold() not in _POSTGRESQL_ENGLISH_STOPWORDS]
    return list(dict.fromkeys(terms))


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
    database: DatabaseRuntime | None = None,
) -> list[RetrievedChunk]:
    """Return matching chunks using the lexical backend selected by DatabaseRuntime.

    Explicit SQLite callers retain FTS5 BM25. PostgreSQL callers use native
    full-text search and its ``simple`` configuration; that score is not BM25.
    Legacy db_path calls remain available for isolated SQLite tooling and tests.
    """
    if database is not None and database.dialect == "postgresql":
        return [
            RetrievedChunk.model_validate(chunk.model_dump(exclude={"ts_rank_cd_score"}))
            for chunk in search_chunks_postgresql_with_scores(
                query, top_k=top_k, database=database
            )
        ]
    scored_chunks = search_chunks_with_scores(
        query, top_k=top_k, db_path=db_path, database=database
    )
    return [
        RetrievedChunk.model_validate(chunk.model_dump(exclude={"bm25_score"}))
        for chunk in scored_chunks
    ]


def search_chunks_with_scores(
    query: str,
    *,
    top_k: int = 5,
    db_path: Path | str | None = None,
    database: DatabaseRuntime | None = None,
) -> list[BM25RetrievedChunk]:
    """Return SQLite FTS5 BM25-ranked chunks with original BM25 scores."""
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")

    query_terms = list(dict.fromkeys(_WORD_RE.findall(query)))
    if not query_terms:
        return []

    if database is not None and database.dialect != "sqlite":
        raise ValueError("FTS5 retrieval requires an explicit SQLite database")
    owns_engine = database is None
    engine = (
        create_sqlite_engine(resolve_database_path(db_path))
        if owns_engine
        else database.engine
    )
    try:
        if owns_engine:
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
        if owns_engine:
            engine.dispose()


def search_chunks_postgresql_with_scores(
    query: str,
    *,
    top_k: int = 5,
    database: DatabaseRuntime | None,
) -> list[PostgreSQLLexicalRetrievedChunk]:
    """Search PostgreSQL tsvector rows using parameterized ``plainto_tsquery``.

    The ``simple`` configuration has no English-only stemming or stop-word
    behavior. It tokenizes across scripts, but is not a Hindi/Hinglish linguistic
    analyzer; multilingual retrieval quality requires corpus-level evaluation.
    """
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    if database is None:
        raise DatabaseUnavailableError(
            "PostgreSQL lexical retrieval requires an explicit database runtime."
        )
    if database.dialect != "postgresql":
        raise ValueError("PostgreSQL lexical retrieval requires PostgreSQL")

    # Keep the existing query policy: punctuation is a separator and all unique
    # Unicode word tokens must match. plainto_tsquery receives data, never SQL.
    query_terms = _postgresql_query_terms(query)
    if not query_terms:
        return []

    statement = sql_text(
        """
        WITH query_terms AS (
            SELECT plainto_tsquery('simple', :query) AS query
        )
        SELECT ts_rank_cd(c.search_vector, q.query) AS ts_rank_cd_score,
               c.id AS chunk_id, c.document_id, c.chunk_index, c.text,
               c.source_url, c.canonical_url, c.title, c.category,
               c.section_heading, c.page_number, c.content_sha256, c.fetched_at
        FROM document_chunks AS c
        CROSS JOIN query_terms AS q
        WHERE c.search_vector @@ q.query
        ORDER BY ts_rank_cd(c.search_vector, q.query) DESC,
                 c.document_id ASC, c.chunk_index ASC, c.id ASC
        LIMIT :top_k
        """
    )
    try:
        with database.session() as session:
            rows = session.execute(
                statement,
                {"query": " ".join(query_terms), "top_k": top_k},
            ).mappings().all()
    except SQLAlchemyError:
        raise DatabaseUnavailableError(
            "PostgreSQL lexical retrieval could not complete."
        ) from None
    return [PostgreSQLLexicalRetrievedChunk.model_validate(row) for row in rows]
