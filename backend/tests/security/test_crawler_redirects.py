"""Offline redirect-scope and failed-crawl indexing regression tests."""

from __future__ import annotations

import csv
from pathlib import Path
import sys

import httpx
import respx
import pytest
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crawler.fetcher import fetch_url
from app.crawler.robots import parse_robots_txt
from app.database.session import create_session_factory, create_sqlite_engine
from app.ingestion.pipeline import run_crawl_pipeline
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument


_START = "https://www.au.bank.in/redirect-source"
_ROBOTS = parse_robots_txt(
    "User-agent: *\nAllow: /\nDisallow: /private/\n",
    source_url="https://www.au.bank.in/robots.txt",
)


@pytest.mark.parametrize(
    "target",
    [
        "http://localhost/admin",
        "http://127.0.0.1/admin",
        "http://10.0.0.1/metadata",
        "http://192.168.1.1/metadata",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/admin",
    ],
)
@respx.mock
def test_redirects_to_localhost_and_private_addresses_are_blocked(
    target: str,
) -> None:
    start = respx.get(_START).mock(
        return_value=httpx.Response(302, headers={"Location": target})
    )
    private = respx.get(target).mock(return_value=httpx.Response(200))

    with httpx.Client() as client:
        result = fetch_url(
            _START,
            client=client,
            robots_doc=_ROBOTS,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-security-test",
        )

    assert start.call_count == 1
    assert private.call_count == 0
    assert result.outcome == "skipped"
    assert result.reason.startswith("redirect_blocked:")
    assert not result.content_bytes


@pytest.mark.parametrize(
    "target",
    [
        "file:///private/secret",
        "javascript:alert(1)",
        "ftp://www.au.bank.in/private/resource",
        "https://www.au.bank.in:bad/resource",
        "https://",
        "https://www.au.bank.in\\@outside.invalid/resource",
    ],
)
@respx.mock
def test_unsupported_or_malformed_redirect_urls_are_never_requested(
    target: str,
) -> None:
    start = respx.get(_START).mock(
        return_value=httpx.Response(302, headers={"Location": target})
    )

    with httpx.Client() as client:
        result = fetch_url(
            _START,
            client=client,
            robots_doc=_ROBOTS,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-security-test",
        )

    assert result.outcome in {"skipped", "failed"}
    assert result.reason in {"invalid_redirect_url", "invalid_response"} or result.reason.startswith(
        "redirect_blocked:"
    )
    assert target not in result.reason
    assert start.call_count == 1


@respx.mock
def test_redirect_hop_limit_stops_before_requesting_the_next_target() -> None:
    routes = []
    for index in range(4):
        routes.append(
            respx.get(f"https://www.au.bank.in/hop-{index}").mock(
                return_value=httpx.Response(
                    302,
                    headers={"Location": f"/hop-{index + 1}"},
                )
            )
        )

    with httpx.Client() as client:
        result = fetch_url(
            "https://www.au.bank.in/hop-0",
            client=client,
            robots_doc=_ROBOTS,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-security-test",
            max_redirects=2,
        )

    assert [route.call_count for route in routes] == [1, 1, 1, 0]
    assert result.outcome == "failed"
    assert result.reason == "too_many_redirects"


@respx.mock
def test_redirect_cannot_bypass_domain_or_robots_restrictions() -> None:
    external = "https://outside.invalid/public"
    disallowed = "https://www.au.bank.in/private/target"
    external_source = respx.get("https://www.au.bank.in/external").mock(
        return_value=httpx.Response(302, headers={"Location": external})
    )
    external_target = respx.get(external).mock(return_value=httpx.Response(200))
    robots_source = respx.get("https://www.au.bank.in/robots-redirect").mock(
        return_value=httpx.Response(302, headers={"Location": disallowed})
    )
    robots_target = respx.get(disallowed).mock(return_value=httpx.Response(200))

    with httpx.Client() as client:
        external_result = fetch_url(
            "https://www.au.bank.in/external",
            client=client,
            robots_doc=_ROBOTS,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-security-test",
        )
        robots_result = fetch_url(
            "https://www.au.bank.in/robots-redirect",
            client=client,
            robots_doc=_ROBOTS,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-security-test",
        )

    assert external_source.call_count == robots_source.call_count == 1
    assert external_target.call_count == robots_target.call_count == 0
    assert external_result.outcome == robots_result.outcome == "skipped"
    assert "out_of_scope_domain" in external_result.reason
    assert "robots_disallowed" in robots_result.reason


@respx.mock
def test_blocked_redirect_is_not_persisted_as_a_document_or_search_chunk(
    tmp_path: Path,
) -> None:
    inventory = tmp_path / "inventory.csv"
    database_path = tmp_path / "crawl.sqlite3"
    robots_path = tmp_path / "robots.txt"
    start = "https://www.au.bank.in/security-redirect"
    target = "https://www.au.bank.in/private/synthetic"
    with inventory.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "normalized_url",
                "original_url",
                "category",
                "eligible",
                "exclusion_reasons",
            ),
        )
        writer.writeheader()
        writer.writerow(
            {
                "normalized_url": start,
                "original_url": start,
                "category": "html",
                "eligible": "true",
                "exclusion_reasons": "",
            }
        )
    robots_path.write_text("User-agent: *\nAllow: /\nDisallow: /private/\n", encoding="utf-8")
    source = respx.get(start).mock(
        return_value=httpx.Response(302, headers={"Location": target})
    )
    destination = respx.get(target).mock(return_value=httpx.Response(200, text="synthetic"))

    summary = run_crawl_pipeline(
        mode="smoke",
        db_path=database_path,
        inventory_csv_path=inventory,
        robots_file=robots_path,
        allowed_hosts={"www.au.bank.in"},
        request_delay_seconds=0,
        limit=1,
        sleep_fn=lambda _seconds: None,
    )

    engine = create_sqlite_engine(database_path)
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            state = session.get(CrawlUrlState, start)
            documents = session.scalars(select(CrawledDocument)).all()
            chunks = session.scalars(select(DocumentChunk)).all()
    finally:
        engine.dispose()

    assert source.call_count == 1
    assert destination.call_count == 0
    assert summary.skipped_in_run == 1
    assert state is not None and state.status == "skipped"
    assert documents == []
    assert chunks == []
