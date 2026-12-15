"""Batched, explicitly addressed read-only access to stored provenance metadata."""

from __future__ import annotations

from collections.abc import Collection
from contextlib import closing
from pathlib import Path
import sqlite3

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.models.crawl import CrawlUrlState, CrawledDocument
from app.retrieval.database import resolve_repository_path
from app.schemas.evidence import SourceMetadata


_SOURCE_METADATA_QUERY = """
    SELECT
        d.id AS document_id,
        d.title AS title,
        d.source_url AS source_url,
        d.final_url AS final_url,
        d.canonical_url AS canonical_url,
        d.published_at AS published_at,
        d.fetched_at AS fetched_at,
        d.content_sha256 AS content_sha256,
        u.lastmod AS lastmod,
        u.last_modified_header AS last_modified_header,
        u.etag AS etag,
        u.final_url AS url_state_final_url,
        u.canonical_url AS url_state_canonical_url
    FROM crawled_documents AS d
    LEFT JOIN crawl_urls AS u ON d.normalized_url = u.normalized_url
    WHERE d.id IN ({placeholders})
"""


def load_source_metadata(
    document_ids: Collection[int],
    *,
    database: DatabaseRuntime | None = None,
    db_path: Path | str | None = None,
) -> dict[int, SourceMetadata]:
    """Load provenance through the supplied runtime or legacy SQLite path.

    Application services pass the app-scoped runtime and use SQLAlchemy sessions.
    The explicit path interface remains for isolated SQLite tests and tooling.
    """
    ids = tuple(dict.fromkeys(document_ids))
    if not ids:
        return {}

    if database is not None:
        statement = (
            select(
                CrawledDocument.id.label("document_id"),
                CrawledDocument.title.label("title"),
                CrawledDocument.source_url.label("source_url"),
                CrawledDocument.final_url.label("final_url"),
                CrawledDocument.canonical_url.label("canonical_url"),
                CrawledDocument.published_at.label("published_at"),
                CrawledDocument.fetched_at.label("fetched_at"),
                CrawledDocument.content_sha256.label("content_sha256"),
                CrawlUrlState.lastmod.label("lastmod"),
                CrawlUrlState.last_modified_header.label("last_modified_header"),
                CrawlUrlState.etag.label("etag"),
                CrawlUrlState.final_url.label("url_state_final_url"),
                CrawlUrlState.canonical_url.label("url_state_canonical_url"),
            )
            .outerjoin(
                CrawlUrlState,
                CrawledDocument.normalized_url == CrawlUrlState.normalized_url,
            )
            .where(CrawledDocument.id.in_(ids))
        )
        try:
            with database.session() as session:
                rows = session.execute(statement).mappings().all()
        except SQLAlchemyError:
            raise DatabaseUnavailableError(
                "Source provenance could not be loaded from the configured database."
            ) from None
        return {row["document_id"]: SourceMetadata(**row) for row in rows}

    if db_path is None:
        raise ValueError("db_path is required when document_ids is non-empty")

    resolved_path = resolve_repository_path(db_path)
    if not resolved_path.is_file():
        raise FileNotFoundError(f"Source metadata database does not exist: {resolved_path}")

    uri = f"{resolved_path.as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            placeholders = ", ".join("?" for _ in ids)
            query = _SOURCE_METADATA_QUERY.format(placeholders=placeholders)
            rows = connection.execute(query, ids).fetchall()
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"Could not read source metadata database in read-only mode: {resolved_path}"
        ) from exc

    return {
        row["document_id"]: SourceMetadata(
            document_id=row["document_id"],
            title=row["title"],
            source_url=row["source_url"],
            final_url=row["final_url"],
            canonical_url=row["canonical_url"],
            published_at=row["published_at"],
            lastmod=row["lastmod"],
            last_modified_header=row["last_modified_header"],
            etag=row["etag"],
            url_state_final_url=row["url_state_final_url"],
            url_state_canonical_url=row["url_state_canonical_url"],
            fetched_at=row["fetched_at"],
            content_sha256=row["content_sha256"],
        )
        for row in rows
    }
