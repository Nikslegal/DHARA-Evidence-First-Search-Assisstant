"""CLI entrypoint for DHARA website content crawling (smoke, full, and resume)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.ingestion.pipeline import run_crawl_pipeline  # noqa: E402


def _resolve_repo_path(path_value: str | Path) -> Path:
    """Resolve relative config paths against the repository root."""
    path = Path(path_value)
    return path if path.is_absolute() else (REPO_ROOT / path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for crawler execution."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Run DHARA's polite website content crawler with SQLite persistence."
    )
    parser.add_argument(
        "--mode",
        choices=("smoke", "full", "resume"),
        required=True,
        help="Crawl mode: smoke (limited sample), full (all eligible in batches), or resume.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum pending URLs to process (defaults to 10 in smoke mode, unlimited in full/resume).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=settings.crawler_batch_size,
        help="Number of URLs processed per committed SQLite batch (default: %(default)s).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=settings.crawler_request_delay_seconds,
        help="Minimum delay in seconds between requests to the same host (default: %(default)s).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=_resolve_repo_path(settings.crawler_sqlite_path),
        help="SQLite database path for crawl state and extracted documents.",
    )
    parser.add_argument(
        "--inventory-csv",
        type=Path,
        default=_resolve_repo_path(settings.crawler_inventory_csv_path),
        help="Path to sitemap_inventory.csv.",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "crawl_run_summary.json",
        help="Output JSON path for run summary.",
    )
    parser.add_argument(
        "--robots-file",
        type=Path,
        default=None,
        help="Optional local robots.txt path instead of fetching live robots.txt.",
    )
    parser.add_argument(
        "--no-fetch-robots",
        action="store_true",
        help="Skip fetching live robots.txt (only recommended with --robots-file).",
    )
    return parser.parse_args(argv)


_OUTCOME_LABELS = {
    "completed_successfully": "Run completed successfully",
    "completed_with_failures": "Run completed with failures",
    "blocked_by_website_access": "Blocked by website access (0 documents extracted)",
    "no_pending_urls": "No pending URLs remaining",
}


def main(argv: list[str] | None = None) -> int:
    """Run the requested crawl mode and print verified run statistics."""
    args = parse_args(argv)
    settings = get_settings()

    summary = run_crawl_pipeline(
        mode=args.mode,
        db_path=args.db_path,
        inventory_csv_path=args.inventory_csv,
        base_url=settings.crawler_base_url,
        user_agent=settings.crawler_user_agent,
        allowed_hosts=set(settings.crawler_allowed_hosts),
        limit=args.limit,
        batch_size=args.batch_size,
        timeout_seconds=settings.crawler_timeout_seconds,
        max_response_bytes=settings.crawler_max_response_bytes,
        request_delay_seconds=args.delay,
        max_retries=settings.crawler_max_retries,
        backoff_base_seconds=settings.crawler_backoff_base_seconds,
        max_retry_after_seconds=settings.crawler_max_retry_after_seconds,
        robots_file=args.robots_file,
        fetch_robots=not args.no_fetch_robots,
        summary_json_path=args.summary_json,
    )

    outcome_label = _OUTCOME_LABELS.get(summary.status, summary.status)
    print(f"Run ID: {summary.run_id}")
    print(f"Mode: {summary.mode} (status={summary.status})")
    print(f"Outcome: {outcome_label}")
    print(f"Batches completed: {summary.batches_completed}")
    print(
        "Run counts -> "
        f"processed={summary.processed_in_run}, "
        f"success={summary.success_in_run}, "
        f"failed={summary.failed_in_run}, "
        f"skipped={summary.skipped_in_run}"
    )
    if summary.discovered_pdfs_queued or summary.discovered_pdfs_skipped:
        print(
            "Linked PDFs discovered -> "
            f"queued={summary.discovered_pdfs_queued}, "
            f"skipped={summary.discovered_pdfs_skipped}"
        )
    if summary.failure_reason_counts:
        print(f"Failure reasons -> {summary.failure_reason_counts}")
    print(
        "DB totals -> "
        f"total={summary.total_db_urls}, "
        f"success={summary.db_success_total}, "
        f"failed={summary.db_failed_total}, "
        f"skipped={summary.db_skipped_total}, "
        f"pending={summary.db_pending_total}"
    )
    print(f"SQLite DB: {summary.db_path}")
    print(f"Summary JSON: {args.summary_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
