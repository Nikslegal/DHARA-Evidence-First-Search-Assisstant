# DHARA refresh pipeline

The refresh manager preserves the existing separation of operations:

1. Start validation and a process-local job lock.
2. Run `run_crawl_pipeline()` using the configured SQLite source.
3. Run `run_indexing_pipeline()` transactionally.
4. Optionally run `publish_sqlite_to_postgresql()`.
5. Validate aggregate source counts.

The implementation is a safe local/demo background mechanism, not a durable
distributed queue. It prevents duplicate jobs in one API process. The Celery,
Redis, and scheduler configuration is not enough to claim a distributed 24-hour
refresh is operational. Production deployment must use one singleton managed
worker or scheduler that invokes this refresh service and a distributed lock.

Until a distributed lock or external queue is implemented, run refresh
execution with exactly one API worker. The in-process lock prevents duplicate
jobs within that worker but does not coordinate multiple Uvicorn processes.
`REFRESH_PUBLISH_ENABLED` is a server-side backend switch and defaults to
`false`; publish requests are rejected unless the switch is enabled explicitly.

Supported crawl modes are `smoke`, `full`, and `resume`. Publishing occurs only
when the request sets `publish=true`, PostgreSQL is configured, and the target
runtime is PostgreSQL. Pipeline failures are recorded as safe aggregate/stage
errors; the existing published index is not reset.
