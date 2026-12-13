"""CLI entrypoint to run DHARA's AU Bank robots.txt and sitemap discovery."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.crawler.sitemap import (  # noqa: E402
    discover_local_sitemaps,
    discover_sitemaps,
    write_discovery_reports,
)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for live or local sitemap discovery."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Discover and inventory AU Bank URLs from robots.txt and XML sitemaps."
    )
    parser.add_argument(
        "--local-dir",
        type=Path,
        default=None,
        help="Inspect local XML/gzip sitemap files in this directory without requesting live sitemap URLs.",
    )
    parser.add_argument(
        "--robots-file",
        type=Path,
        default=None,
        help="Optional local robots.txt file to apply instead of fetching robots.txt.",
    )
    parser.add_argument(
        "--no-fetch-robots",
        action="store_true",
        help="In --local-dir mode, skip fetching live robots.txt if no --robots-file is supplied.",
    )
    parser.add_argument(
        "--base-url",
        default=settings.crawler_base_url,
        help="Target public website base URL (default: %(default)s)",
    )
    parser.add_argument(
        "--inventory-csv",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "sitemap_inventory.csv",
        help="Output CSV path for deduplicated URL inventory.",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "discovery_summary.json",
        help="Output JSON path for discovery summary.",
    )
    parser.add_argument(
        "--missing-sitemaps",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "missing_sitemaps.txt",
        help="Output text file listing any child sitemaps missing from --local-dir.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=settings.crawler_request_delay_seconds,
        help="Polite delay in seconds between live sitemap HTTP requests.",
    )
    return parser.parse_args()


def main() -> int:
    """Run sitemap discovery, write reports, and print verified summary metrics."""
    args = parse_args()
    settings = get_settings()

    if args.local_dir is not None:
        report = discover_local_sitemaps(
            args.local_dir,
            base_url=args.base_url,
            user_agent=settings.crawler_user_agent,
            allowed_hosts=set(settings.crawler_allowed_hosts),
            robots_file=args.robots_file,
            fetch_robots=not args.no_fetch_robots,
            timeout=settings.crawler_timeout_seconds,
        )
    else:
        report = discover_sitemaps(
            base_url=args.base_url,
            user_agent=settings.crawler_user_agent,
            allowed_hosts=set(settings.crawler_allowed_hosts),
            timeout=settings.crawler_timeout_seconds,
            request_delay_seconds=args.delay,
            max_sitemaps=settings.crawler_max_sitemaps,
            max_depth=settings.crawler_max_sitemap_depth,
        )

    write_discovery_reports(
        report,
        inventory_csv_path=args.inventory_csv,
        summary_json_path=args.summary_json,
        missing_sitemaps_path=args.missing_sitemaps,
    )

    robots_info = report.summary["robots"]
    sitemaps_info = report.summary["sitemaps"]
    urls_info = report.summary["urls"]
    cats = urls_info["eligible_category_counts"]

    print(f"Mode: {report.summary['mode']}")
    print(f"Discovery complete: {report.summary['discovery_complete']}")
    print(f"Base URL: {report.base_url}")
    print(f"robots.txt: {robots_info['url']} (HTTP {robots_info['status_code']})")
    print(f"User-agent groups found: {robots_info['user_agent_groups_count']}")
    print(f"Sitemaps processed: {sitemaps_info['sitemaps_processed_count']}")
    print(f"Missing child sitemaps: {sitemaps_info['missing_sitemaps_count']}")
    print(f"Total discovered URLs: {urls_info['total_discovered_urls']}")
    print(f"Unique URLs: {urls_info['unique_urls_count']}")
    print(f"Unique eligible URLs: {urls_info['unique_eligible_urls_count']}")
    print(
        "Eligible breakdown -> "
        f"HTML (non-blog): {cats['html_non_blog']}, "
        f"Blog: {cats['blog']}, "
        f"HTML (total): {cats['html_total']}, "
        f"PDF: {cats['pdf']}"
    )
    print(f"Unique excluded URLs: {urls_info['unique_excluded_urls_count']}")
    print(f"Inventory CSV: {args.inventory_csv}")
    print(f"Summary JSON: {args.summary_json}")
    print(f"Missing sitemaps TXT: {args.missing_sitemaps}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
