"""Offline unit tests for polite HTTP fetching, retries, SQLite persistence, and resume."""

from __future__ import annotations

import csv
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pymupdf
import respx
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crawler.cli import main as cli_main, parse_args  # noqa: E402
from app.crawler.fetcher import PerHostRateLimiter, fetch_url, parse_retry_after_seconds  # noqa: E402
from app.crawler.robots import parse_robots_txt  # noqa: E402
from app.database.session import create_session_factory, create_sqlite_engine, init_db  # noqa: E402
from app.ingestion.pipeline import _soft_404_reason, run_crawl_pipeline  # noqa: E402
from app.models.crawl import CrawlRunCheckpoint, CrawlUrlState, CrawledDocument, DocumentPage  # noqa: E402

ROBOTS_TXT = """
User-agent: *
Allow: /
Disallow: /sample-homepage
"""


def _make_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "PDF Page 1 Public Tariff")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "PDF Page 2 Public Terms")
    data = doc.tobytes()
    doc.close()
    return data


def _write_inventory_csv(csv_path: Path) -> None:
    rows = [
        ("https://www.au.bank.in/a-home", "html", "true", "", "true"),
        ("https://www.au.bank.in/b-blog", "blog", "true", "", "true"),
        ("https://www.au.bank.in/c-doc.pdf", "pdf", "true", "", "true"),
        ("https://www.au.bank.in/d-blocked-cf", "html", "true", "", "true"),
        ("https://www.au.bank.in/e-redirect-login", "html", "true", "", "true"),
        ("https://www.au.bank.in/sample-homepage", "html", "false", "robots_disallowed", "false"),
        ("https://www.au.bank.in/netbanking", "html", "false", "authenticated_or_private_scope", "true"),
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "normalized_url",
                "original_url",
                "alternate_urls",
                "category",
                "resource_type",
                "is_blog",
                "host",
                "lastmod",
                "sitemap_source",
                "sitemap_sources",
                "occurrence_count",
                "eligible",
                "exclusion_reasons",
                "robots_allowed",
                "robots_matched_rule",
            ],
        )
        writer.writeheader()
        for url, cat, elig, reasons, r_allowed in rows:
            writer.writerow(
                {
                    "normalized_url": url,
                    "original_url": url,
                    "alternate_urls": "",
                    "category": cat,
                    "resource_type": "pdf" if cat == "pdf" else "html",
                    "is_blog": "true" if cat == "blog" else "false",
                    "host": "www.au.bank.in",
                    "lastmod": "",
                    "sitemap_source": "https://www.au.bank.in/sitemap.xml",
                    "sitemap_sources": "https://www.au.bank.in/sitemap.xml",
                    "occurrence_count": "1",
                    "eligible": elig,
                    "exclusion_reasons": reasons,
                    "robots_allowed": r_allowed,
                    "robots_matched_rule": "",
                }
            )


def test_rate_limiter_and_retry_after_parsing() -> None:
    sleeps: list[float] = []
    clock = [10.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    limiter = PerHostRateLimiter(1.0, sleep_fn=fake_sleep, monotonic_fn=fake_monotonic)
    limiter.wait_for_host("www.au.bank.in")
    clock[0] += 0.25
    limiter.wait_for_host("www.au.bank.in")

    assert sleeps == [0.75]
    assert parse_retry_after_seconds("12") == 12.0
    assert parse_retry_after_seconds("300", max_seconds=60.0) == 60.0
    assert parse_retry_after_seconds("invalid") is None


def test_soft_404_detection_is_narrow_and_does_not_reject_short_valid_pages() -> None:
    cases = [
        (
            "  404  ",
            "We are sorry, the requested page no longer exists. Please visit our home page.",
            "soft_404:title_404",
        ),
        (
            "Page unavailable",
            "Sorry, the page you are looking for no longer exists. Please check the address.",
            "soft_404:not_found_message",
        ),
        ("Director Profile", "Director profile.", None),
        ("Branch Notice", "Closed on 26 January.", None),
        (
            "Savings Account",
            "Customers can open a savings account after reviewing the published eligibility requirements and applicable terms.",
            None,
        ),
    ]

    for title, extracted_text, expected_reason in cases:
        extracted = SimpleNamespace(title=title, extracted_text=extracted_text)
        assert _soft_404_reason(extracted) == expected_reason

    valid_page = SimpleNamespace(title="Account details", extracted_text="Current account information.")
    assert _soft_404_reason(
        valid_page,
        requested_url="https://www.au.bank.in/a-product?source=sitemap",
        final_url="https://www.au.bank.in/",
    ) == "soft_404:redirected_to_homepage"
    assert _soft_404_reason(
        valid_page,
        requested_url="https://www.au.bank.in/",
        final_url="https://www.au.bank.in/",
    ) is None
    assert _soft_404_reason(
        valid_page,
        requested_url="https://www.au.bank.in/old-product",
        final_url="https://www.au.bank.in/current-product",
    ) is None
    assert _soft_404_reason(
        valid_page,
        requested_url="https://www.au.bank.in/old-product",
        final_url="https://www.au.bank.in/",
    ) == "soft_404:redirected_to_homepage"


@respx.mock
def test_soft_404_response_is_skipped_and_not_persisted(tmp_path: Path) -> None:
    inventory_path = tmp_path / "inventory.csv"
    db_path = tmp_path / "soft_404.db"
    robots_path = tmp_path / "robots.txt"
    _write_inventory_csv(inventory_path)
    inventory_path.write_text(
        inventory_path.read_text(encoding="utf-8").replace(
            "https://www.au.bank.in/a-home", "https://www.au.bank.in/404"
        ),
        encoding="utf-8",
    )
    robots_path.write_text(ROBOTS_TXT, encoding="utf-8")
    respx.get("https://www.au.bank.in/404").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=(
                "<html><head><title>404</title></head><body><main>"
                "<h1>Page unavailable</h1><p>The requested page no longer exists. "
                "Please use the site navigation to find current information.</p>"
                "</main></body></html>"
            ),
        )
    )

    summary = run_crawl_pipeline(
        mode="smoke",
        db_path=db_path,
        inventory_csv_path=inventory_path,
        robots_file=robots_path,
        limit=1,
        request_delay_seconds=0.0,
        sleep_fn=lambda _: None,
    )

    assert summary.success_in_run == 0
    assert summary.skipped_in_run == 1
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        state = session.get(CrawlUrlState, "https://www.au.bank.in/404")
        assert state is not None
        assert state.status == "skipped"
        assert state.status_reason == "soft_404:title_404"
        assert session.scalar(
            select(CrawledDocument).where(
                CrawledDocument.normalized_url == "https://www.au.bank.in/404"
            )
        ) is None
    engine.dispose()


@respx.mock
def test_homepage_redirect_response_is_skipped_and_not_persisted(tmp_path: Path) -> None:
    inventory_path = tmp_path / "inventory.csv"
    db_path = tmp_path / "homepage_redirect.db"
    robots_path = tmp_path / "robots.txt"
    _write_inventory_csv(inventory_path)
    inventory_rows = inventory_path.read_text(encoding="utf-8").splitlines()
    inventory_path.write_text(
        "\n".join(
            [inventory_rows[0], inventory_rows[1].replace(
                "https://www.au.bank.in/a-home", "https://www.au.bank.in/old-product"
            )]
        ) + "\n",
        encoding="utf-8",
    )
    robots_path.write_text(ROBOTS_TXT, encoding="utf-8")
    respx.get("https://www.au.bank.in/old-product").mock(
        return_value=httpx.Response(
            302,
            headers={"location": "https://www.au.bank.in/"},
        )
    )
    respx.get("https://www.au.bank.in/").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><head><title>AU Bank</title></head><body>Welcome.</body></html>",
        )
    )

    summary = run_crawl_pipeline(
        mode="smoke",
        db_path=db_path,
        inventory_csv_path=inventory_path,
        robots_file=robots_path,
        limit=1,
        request_delay_seconds=0.0,
        sleep_fn=lambda _: None,
    )

    assert summary.success_in_run == 0
    assert summary.skipped_in_run == 1
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        state = session.get(CrawlUrlState, "https://www.au.bank.in/old-product")
        assert state is not None
        assert state.status == "skipped"
        assert state.status_reason == "soft_404:redirected_to_homepage"
        assert session.scalar(
            select(CrawledDocument).where(
                CrawledDocument.normalized_url == "https://www.au.bank.in/old-product"
            )
        ) is None
    engine.dispose()


@respx.mock
def test_fetch_handles_429_retry_after_redirects_and_cf_block() -> None:
    robots_doc = parse_robots_txt(ROBOTS_TXT, source_url="https://www.au.bank.in/robots.txt")
    sleeps: list[float] = []

    route_429 = respx.get("https://www.au.bank.in/rate-limited").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(200, text="<html><title>Recovered</title><body><p>OK page content here.</p></body></html>"),
        ]
    )
    respx.get("https://www.au.bank.in/cf-gated").mock(
        return_value=httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="Just a moment")
    )
    respx.get("https://www.au.bank.in/redir-to-private").mock(
        return_value=httpx.Response(302, headers={"Location": "https://www.au.bank.in/login"})
    )
    private_route = respx.get("https://www.au.bank.in/login").mock(
        return_value=httpx.Response(200, text="Login")
    )

    with httpx.Client() as client:
        res_429 = fetch_url(
            "https://www.au.bank.in/rate-limited",
            client=client,
            robots_doc=robots_doc,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-EvidenceBot/0.1",
            sleep_fn=sleeps.append,
        )
        res_cf = fetch_url(
            "https://www.au.bank.in/cf-gated",
            client=client,
            robots_doc=robots_doc,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-EvidenceBot/0.1",
            sleep_fn=sleeps.append,
        )
        res_redir = fetch_url(
            "https://www.au.bank.in/redir-to-private",
            client=client,
            robots_doc=robots_doc,
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-EvidenceBot/0.1",
            sleep_fn=sleeps.append,
        )

    assert route_429.call_count == 2
    assert sleeps == [3.0]
    assert res_429.outcome == "fetched"
    assert res_429.retry_count == 1
    assert res_cf.outcome == "failed"
    assert res_cf.reason == "http_403_cf_mitigated_challenge"
    assert res_redir.outcome == "skipped"
    assert "redirect_blocked" in res_redir.reason
    assert private_route.call_count == 0


@respx.mock
def test_smoke_and_resume_pipeline_with_batch_checkpoints(tmp_path: Path) -> None:
    inv_csv = tmp_path / "sitemap_inventory.csv"
    db_path = tmp_path / "crawl.db"
    robots_path = tmp_path / "robots.txt"
    summary_path = tmp_path / "crawl_run_summary.json"

    _write_inventory_csv(inv_csv)
    robots_path.write_text(ROBOTS_TXT, encoding="utf-8")
    pdf_bytes = _make_pdf_bytes()

    respx.get("https://www.au.bank.in/a-home").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><title>Home</title><body><main><h1>AU Bank</h1><p>Welcome to AU Small Finance Bank public savings page.</p></main></body></html>",
        )
    )
    respx.get("https://www.au.bank.in/b-blog").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><title>Blog</title><meta property='article:published_time' content='2026-10-10' /><body><article><h1>Savings Tips</h1><p>Automate your monthly savings effectively with a recurring deposit.</p></article></body></html>",
        )
    )
    respx.get("https://www.au.bank.in/c-doc.pdf").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=pdf_bytes,
        )
    )
    respx.get("https://www.au.bank.in/d-blocked-cf").mock(
        return_value=httpx.Response(
            403,
            headers={"cf-mitigated": "challenge", "content-type": "text/html"},
            text="Just a moment...",
        )
    )
    respx.get("https://www.au.bank.in/e-redirect-login").mock(
        return_value=httpx.Response(302, headers={"Location": "https://www.au.bank.in/login"})
    )

    # 1. Smoke run of 2 URLs (a-home, b-blog)
    smoke_summary = run_crawl_pipeline(
        mode="smoke",
        db_path=db_path,
        inventory_csv_path=inv_csv,
        robots_file=robots_path,
        limit=2,
        batch_size=1,
        request_delay_seconds=0.0,
        summary_json_path=summary_path,
        sleep_fn=lambda _: None,
    )
    assert smoke_summary.processed_in_run == 2
    assert smoke_summary.success_in_run == 2
    assert smoke_summary.batches_completed == 2
    assert smoke_summary.db_skipped_total == 2  # sample-homepage + netbanking never crawled
    assert smoke_summary.db_pending_total == 3  # c-doc.pdf, d-blocked-cf, e-redirect-login

    # 2. Resume run processes remaining 3 pending URLs in batches
    resume_summary = run_crawl_pipeline(
        mode="resume",
        db_path=db_path,
        inventory_csv_path=inv_csv,
        robots_file=robots_path,
        batch_size=2,
        request_delay_seconds=0.0,
        summary_json_path=summary_path,
        sleep_fn=lambda _: None,
    )
    assert resume_summary.status == "completed_with_failures"
    assert resume_summary.processed_in_run == 3
    assert resume_summary.success_in_run == 1  # c-doc.pdf
    assert resume_summary.failed_in_run == 1   # d-blocked-cf
    assert resume_summary.skipped_in_run == 1  # e-redirect-login
    assert resume_summary.batches_completed == 2
    assert resume_summary.db_pending_total == 0
    assert resume_summary.db_success_total == 3
    assert resume_summary.db_failed_total == 1
    assert resume_summary.db_skipped_total == 3

    # Verify SQLite persisted documents, PDF page numbers, and checkpoints
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    SessionLocal = create_session_factory(engine)
    with SessionLocal() as session:
        docs = session.scalars(select(CrawledDocument)).all()
        assert len(docs) == 3
        pdf_doc = session.scalar(
            select(CrawledDocument).where(CrawledDocument.category == "pdf")
        )
        assert pdf_doc is not None
        assert pdf_doc.page_count == 2
        pages = session.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == pdf_doc.id)
            .order_by(DocumentPage.page_number)
        ).all()
        assert [(p.page_number, p.text) for p in pages] == [
            (1, "PDF Page 1 Public Tariff"),
            (2, "PDF Page 2 Public Terms"),
        ]
        checkpoints = session.scalars(select(CrawlRunCheckpoint)).all()
        assert len(checkpoints) == 2
        assert checkpoints[0].status == "completed_successfully"
        assert checkpoints[1].status == "completed_with_failures"
        skipped = session.scalars(
            select(CrawlUrlState).where(CrawlUrlState.status == "skipped")
        ).all()
        assert len(skipped) == 3
    engine.dispose()


@respx.mock
def test_full_mode_discovers_and_crawls_linked_public_pdfs(tmp_path: Path) -> None:
    inv_csv = tmp_path / "sitemap_inventory.csv"
    db_path = tmp_path / "linked_pdf.db"
    robots_path = tmp_path / "robots.txt"

    with inv_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "normalized_url",
                "original_url",
                "alternate_urls",
                "category",
                "resource_type",
                "is_blog",
                "host",
                "lastmod",
                "sitemap_source",
                "sitemap_sources",
                "occurrence_count",
                "eligible",
                "exclusion_reasons",
                "robots_allowed",
                "robots_matched_rule",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "normalized_url": "https://www.au.bank.in/savings",
                "original_url": "https://www.au.bank.in/savings",
                "alternate_urls": "",
                "category": "html",
                "resource_type": "html",
                "is_blog": "false",
                "host": "www.au.bank.in",
                "lastmod": "",
                "sitemap_source": "https://www.au.bank.in/sitemap.xml",
                "sitemap_sources": "https://www.au.bank.in/sitemap.xml",
                "occurrence_count": "1",
                "eligible": "true",
                "exclusion_reasons": "",
                "robots_allowed": "true",
                "robots_matched_rule": "",
            }
        )

    robots_path.write_text(ROBOTS_TXT, encoding="utf-8")
    pdf_bytes = _make_pdf_bytes()

    respx.get("https://www.au.bank.in/savings").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=(
                "<html><title>Savings</title><body><main>"
                "<h1>Savings</h1>"
                "<a href='/docs/tariffs.pdf'>Tariff PDF</a>"
                "<a href='https://evil.example.com/outside.pdf'>External PDF</a>"
                "</main></body></html>"
            ),
        )
    )
    respx.get("https://www.au.bank.in/docs/tariffs.pdf").mock(
        return_value=httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf_bytes)
    )

    summary = run_crawl_pipeline(
        mode="full",
        db_path=db_path,
        inventory_csv_path=inv_csv,
        robots_file=robots_path,
        batch_size=1,
        request_delay_seconds=0.0,
        sleep_fn=lambda _: None,
    )

    assert summary.status == "completed_successfully"
    assert summary.discovered_pdfs_queued == 1
    assert summary.discovered_pdfs_skipped == 1
    assert summary.success_in_run == 2  # /savings + /docs/tariffs.pdf
    assert summary.db_success_total == 2
    assert summary.db_skipped_total == 1  # external PDF blocked by scope
    assert summary.db_pending_total == 0


@respx.mock
def test_cli_reports_blocked_by_website_access(tmp_path: Path, capsys) -> None:
    inv_csv = tmp_path / "sitemap_inventory.csv"
    db_path = tmp_path / "blocked.db"
    robots_path = tmp_path / "robots.txt"
    summary_path = tmp_path / "summary.json"

    _write_inventory_csv(inv_csv)
    robots_path.write_text(ROBOTS_TXT, encoding="utf-8")

    respx.get("https://www.au.bank.in/a-home").mock(
        return_value=httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="Just a moment")
    )

    exit_code = cli_main(
        [
            "--mode",
            "smoke",
            "--limit",
            "1",
            "--delay",
            "0",
            "--db-path",
            str(db_path),
            "--inventory-csv",
            str(inv_csv),
            "--summary-json",
            str(summary_path),
            "--robots-file",
            str(robots_path),
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr().out
    assert "status=blocked_by_website_access" in captured
    assert "Blocked by website access (0 documents extracted)" in captured


def test_cli_parse_args_modes() -> None:
    smoke_args = parse_args(["--mode", "smoke", "--limit", "10"])
    assert smoke_args.mode == "smoke"
    assert smoke_args.limit == 10

    full_args = parse_args(["--mode", "full"])
    assert full_args.mode == "full"
    assert full_args.limit is None

    resume_args = parse_args(["--mode", "resume"])
    assert resume_args.mode == "resume"
