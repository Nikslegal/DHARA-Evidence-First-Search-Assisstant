"""CLI entrypoint to review excluded sitemap URLs before crawling."""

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
    review_excluded_inventory_urls,
    write_exclusion_review_and_update_inventory,
)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for exclusion review."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Review excluded URLs in sitemap_inventory.csv and produce exclusion_review.csv."
    )
    parser.add_argument(
        "--inventory-csv",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "sitemap_inventory.csv",
        help="Path to sitemap_inventory.csv.",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "discovery_summary.json",
        help="Path to discovery_summary.json.",
    )
    parser.add_argument(
        "--review-csv",
        type=Path,
        default=REPO_ROOT / "data" / "reports" / "exclusion_review.csv",
        help="Output path for exclusion_review.csv.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=settings.crawler_request_delay_seconds,
        help="Polite delay in seconds between permitted public-page checks.",
    )
    return parser.parse_args()


def main() -> int:
    """Run exclusion review and update inventory/summary if decisions change."""
    args = parse_args()
    settings = get_settings()

    reviews = review_excluded_inventory_urls(
        args.inventory_csv,
        user_agent=settings.crawler_user_agent,
        timeout=settings.crawler_timeout_seconds,
        request_delay_seconds=args.delay,
        allowed_hosts=set(settings.crawler_allowed_hosts),
    )
    stats = write_exclusion_review_and_update_inventory(
        reviews,
        review_csv_path=args.review_csv,
        inventory_csv_path=args.inventory_csv,
        summary_json_path=args.summary_json,
    )

    print(f"Reviewed excluded URLs: {stats['reviewed_count']}")
    print(f"Promoted to eligible: {stats['promoted_to_eligible_count']}")
    print(f"Final eligible URLs: {stats['final_eligible_count']}")
    print(f"Final excluded URLs: {stats['final_excluded_count']}")
    print(f"Review CSV: {args.review_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
