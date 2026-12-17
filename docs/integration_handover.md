# DHARA integration handover

## Corpus and indexing teammate

- Preserve SQLite crawl state in `crawler_sqlite_path`.
- The indexer creates `CrawledDocument` and `DocumentChunk` records and stores
  384-dimensional validated embeddings.
- Use `publish_sqlite_to_postgresql()` for explicit transactional publication.
- PostgreSQL is the chat/runtime retrieval target.
- The publisher validates stale chunks and rolls back publishing failures.
- Excluded documents must remain excluded by inventory/crawl policy. A
  SARFAESI document retained as a crawl record must have zero retrieval chunks.
- Verify retrieval after publication by running an offline or isolated
  PostgreSQL chat/retrieval test, never a live crawl during unit tests.

## Admin integration

- The dashboard reads aggregate `/api/admin/*` responses only.
- Implemented: authentication, overview, crawl/index monitors, refresh history,
  and local refresh job execution.
- Pending: distributed scheduler/queue, durable job history, and verified 24-hour
  singleton operation.
