"""Offline unit tests for robots.txt parsing and XML/gzip sitemap discovery."""

from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path
import sys

import httpx
import respx

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crawler.robots import (  # noqa: E402
    evaluate_url_against_robots,
    fetch_robots_txt,
    parse_robots_txt,
)
from app.crawler.sitemap import (  # noqa: E402
    classify_url,
    decompress_if_gzip,
    discover_local_sitemaps,
    discover_sitemaps,
    normalize_url,
    parse_sitemap_xml,
    review_excluded_inventory_urls,
    write_discovery_reports,
    write_exclusion_review_and_update_inventory,
)

ROBOTS_FIXTURE = """
# AU Bank sample robots fixture
User-agent: *
Disallow: /login
Disallow: /netbanking/
Disallow: /private/*
Allow: /private/public-faq.html
Crawl-delay: 2

User-agent: Googlebot
User-agent: Bingbot
Disallow: /temp/

Sitemap: https://www.au.bank.in/sitemap-index.xml
Sitemap: https://www.au.bank.in/sitemap-extra.xml
"""

SITEMAP_INDEX_XML = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-pages.xml</loc>
    <lastmod>2026-10-01</lastmod>
  </sitemap>
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-blog.xml.gz</loc>
    <lastmod>2026-10-02</lastmod>
  </sitemap>
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-cycle-a.xml</loc>
  </sitemap>
</sitemapindex>
"""

SITEMAP_PAGES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="https://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://www.au.bank.in/</loc>
    <lastmod>2026-10-01</lastmod>
  </url>
  <url>
    <loc>https://www.au.bank.in/personal-banking/savings-account</loc>
    <lastmod>2026-10-02</lastmod>
  </url>
  <url>
    <loc>https://www.au.bank.in/docs/schedule-of-charges.pdf</loc>
    <lastmod>2026-09-15</lastmod>
  </url>
  <url>
    <loc>https://www.au.bank.in/login</loc>
    <lastmod>2026-09-01</lastmod>
  </url>
  <url>
    <loc>https://www.au.bank.in/private/internal-page</loc>
  </url>
  <url>
    <loc>https://www.au.bank.in/private/public-faq.html</loc>
  </url>
  <url>
    <loc>https://other.example.com/external-page</loc>
  </url>
</urlset>
"""

SITEMAP_BLOG_NS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<sm:urlset xmlns:sm="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sm:url>
    <sm:loc>https://www.au.bank.in/blogs/digital-savings-guide</sm:loc>
    <sm:lastmod>2026-10-03</sm:lastmod>
  </sm:url>
  <sm:url>
    <sm:loc>HTTPS://WWW.AU.BANK.IN/personal-banking/savings-account#overview</sm:loc>
    <sm:lastmod>2026-10-05</sm:lastmod>
  </sm:url>
  <sm:url>
    <sm:loc>https://www.au.bank.in/assets/banner.png</sm:loc>
  </sm:url>
</sm:urlset>
"""

SITEMAP_CYCLE_A_XML = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-cycle-b.xml</loc>
  </sitemap>
</sitemapindex>
"""

SITEMAP_CYCLE_B_XML = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-cycle-a.xml</loc>
  </sitemap>
  <sitemap>
    <loc>https://www.au.bank.in/sitemap-pages.xml</loc>
  </sitemap>
</sitemapindex>
"""

SITEMAP_EXTRA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<urlset>
  <url>
    <loc>https://www.au.bank.in/blog/fixed-deposit-basics</loc>
    <lastmod>2026-10-04</lastmod>
  </url>
  <url>
    <loc>https://www.au.bank.in/my-account/profile</loc>
  </url>
</urlset>
"""


@respx.mock
def test_robots_redirect_to_unapproved_host_is_blocked() -> None:
    allowed = "https://www.au.bank.in/robots.txt"
    blocked = "https://127.0.0.1/private-robots.txt"
    respx.get(allowed).mock(
        return_value=httpx.Response(
            302,
            headers={"location": blocked},
            request=httpx.Request("GET", allowed),
        )
    )
    document = fetch_robots_txt(
        allowed,
        user_agent="DHARA-test",
        allowed_hosts={"www.au.bank.in", "au.bank.in"},
    )
    assert document.error == "redirect_blocked"
    assert document.final_url == blocked


def test_parse_robots_groups_sitemaps_and_rules() -> None:
    doc = parse_robots_txt(ROBOTS_FIXTURE, source_url="https://www.au.bank.in/robots.txt")

    assert doc.is_accessible is True
    assert len(doc.groups) == 2
    assert doc.groups[0].user_agents == ["*"]
    assert doc.groups[0].crawl_delay == 2.0
    assert doc.groups[1].user_agents == ["Googlebot", "Bingbot"]
    assert doc.sitemaps == [
        "https://www.au.bank.in/sitemap-index.xml",
        "https://www.au.bank.in/sitemap-extra.xml",
    ]

    disallowed = evaluate_url_against_robots(
        "https://www.au.bank.in/private/internal",
        doc,
        "DHARA-EvidenceBot/0.1",
    )
    assert disallowed.allowed is False
    assert disallowed.reason == "robots_disallowed"

    # Longest match / Allow overrides wildcard Disallow
    allowed_override = evaluate_url_against_robots(
        "https://www.au.bank.in/private/public-faq.html",
        doc,
        "DHARA-EvidenceBot/0.1",
    )
    assert allowed_override.allowed is True


def test_xml_namespace_and_gzip_parsing() -> None:
    gz_bytes = gzip.compress(SITEMAP_BLOG_NS_XML.encode("utf-8"))
    decompressed, was_gzipped = decompress_if_gzip(
        gz_bytes,
        url="https://www.au.bank.in/sitemap-blog.xml.gz",
    )
    assert was_gzipped is True

    kind, children, entries = parse_sitemap_xml(
        decompressed,
        sitemap_url="https://www.au.bank.in/sitemap-blog.xml.gz",
    )
    assert kind == "urlset"
    assert children == []
    assert len(entries) == 3
    assert entries[0].url == "https://www.au.bank.in/blogs/digital-savings-guide"
    assert entries[0].lastmod == "2026-10-03"


def test_url_normalization_and_classification() -> None:
    assert (
        normalize_url("HTTPS://WWW.AU.BANK.IN:443/loans/home-loan#rates")
        == "https://www.au.bank.in/loans/home-loan"
    )
    assert normalize_url("https://www.au.bank.in") == "https://www.au.bank.in/"
    assert classify_url("https://www.au.bank.in/docs/terms.PDF") == ("pdf", False, "pdf")
    assert classify_url("https://www.au.bank.in/blogs/upi-safety") == ("html", True, "blog")
    assert classify_url("https://www.au.bank.in/savings-account") == ("html", False, "html")
    assert classify_url("https://www.au.bank.in/img/logo.webp") == ("asset", False, "asset")


@respx.mock
def test_recursive_sitemap_discovery_cycles_dedup_and_reports(tmp_path: Path) -> None:
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(
            200,
            text=ROBOTS_FIXTURE,
            headers={"content-type": "text/plain"},
        )
    )
    respx.get("https://www.au.bank.in/sitemap-index.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_INDEX_XML)
    )
    respx.get("https://www.au.bank.in/sitemap-pages.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_PAGES_XML)
    )
    respx.get("https://www.au.bank.in/sitemap-blog.xml.gz").mock(
        return_value=httpx.Response(
            200,
            content=gzip.compress(SITEMAP_BLOG_NS_XML.encode("utf-8")),
            headers={"content-type": "application/gzip"},
        )
    )
    respx.get("https://www.au.bank.in/sitemap-cycle-a.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_CYCLE_A_XML)
    )
    respx.get("https://www.au.bank.in/sitemap-cycle-b.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_CYCLE_B_XML)
    )
    respx.get("https://www.au.bank.in/sitemap-extra.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_EXTRA_XML)
    )

    report = discover_sitemaps(
        base_url="https://www.au.bank.in/",
        user_agent="DHARA-EvidenceBot/0.1",
        allowed_hosts={"www.au.bank.in"},
        request_delay_seconds=0.0,
    )

    # 6 distinct sitemap files processed; cyclic references to cycle-a and pages skipped
    assert report.summary["sitemaps"]["sitemaps_processed_count"] == 6
    assert report.summary["sitemaps"]["skipped_sitemaps_count"] == 2
    skipped_urls = {item["url"] for item in report.skipped_sitemaps}
    assert skipped_urls == {
        "https://www.au.bank.in/sitemap-cycle-a.xml",
        "https://www.au.bank.in/sitemap-pages.xml",
    }

    # 7 + 3 + 2 = 12 raw URLs; 1 duplicate (savings-account with uppercase/fragment) => 11 unique
    assert report.total_discovered_urls == 12
    assert len(report.unique_urls) == 11

    by_norm = {r.normalized_url: r for r in report.unique_urls}
    savings = by_norm["https://www.au.bank.in/personal-banking/savings-account"]
    assert savings.occurrence_count == 2
    assert savings.original_url == "https://www.au.bank.in/personal-banking/savings-account"
    assert savings.alternate_urls == [
        "HTTPS://WWW.AU.BANK.IN/personal-banking/savings-account#overview"
    ]
    assert savings.lastmod == "2026-10-05"
    assert len(savings.sitemap_sources) == 2

    # Eligible: /, savings-account, schedule-of-charges.pdf, private/public-faq.html,
    # blogs/digital-savings-guide, blog/fixed-deposit-basics => 6 eligible
    assert report.summary["urls"]["unique_eligible_urls_count"] == 6
    assert report.summary["urls"]["unique_excluded_urls_count"] == 5
    assert report.summary["urls"]["eligible_category_counts"] == {
        "html_non_blog": 3,
        "blog": 2,
        "html_total": 5,
        "pdf": 1,
        "asset": 0,
    }

    # Verify exclusion reasons
    assert by_norm["https://www.au.bank.in/login"].eligible is False
    assert "authenticated_or_private_scope" in by_norm["https://www.au.bank.in/login"].exclusion_reasons
    assert "robots_disallowed" in by_norm["https://www.au.bank.in/login"].exclusion_reasons
    assert by_norm["https://other.example.com/external-page"].exclusion_reasons == [
        "out_of_scope_domain"
    ]
    assert by_norm["https://www.au.bank.in/my-account/profile"].exclusion_reasons == [
        "authenticated_or_private_scope"
    ]
    assert by_norm["https://www.au.bank.in/assets/banner.png"].exclusion_reasons == [
        "non_document_asset"
    ]

    csv_path = tmp_path / "sitemap_inventory.csv"
    json_path = tmp_path / "discovery_summary.json"
    write_discovery_reports(report, inventory_csv_path=csv_path, summary_json_path=json_path)
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 11
    loaded_summary = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded_summary["urls"]["unique_eligible_urls_count"] == 6


@respx.mock
def test_sitemap_and_robots_allow_scoped_redirect_chains() -> None:
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(302, headers={"location": "/robots-redirect.txt"})
    )
    respx.get("https://www.au.bank.in/robots-redirect.txt").mock(
        return_value=httpx.Response(307, headers={"location": "/robots-v2.txt"})
    )
    respx.get("https://www.au.bank.in/robots-v2.txt").mock(
        return_value=httpx.Response(200, text="Sitemap: https://www.au.bank.in/sitemap-a.xml")
    )
    respx.get("https://www.au.bank.in/sitemap-a.xml").mock(
        return_value=httpx.Response(301, headers={"location": "/sitemap-redirect.xml"})
    )
    respx.get("https://www.au.bank.in/sitemap-redirect.xml").mock(
        return_value=httpx.Response(308, headers={"location": "/sitemap-b.xml"})
    )
    respx.get("https://www.au.bank.in/sitemap-b.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_PAGES_XML)
    )

    report = discover_sitemaps(
        allowed_hosts={"www.au.bank.in"}, request_delay_seconds=0.0
    )
    assert report.robots.is_accessible
    assert report.sitemaps_processed[0].final_url == "https://www.au.bank.in/sitemap-b.xml"
    assert len(report.unique_urls) > 0


@respx.mock
def test_sitemap_redirect_to_unapproved_host_is_not_followed() -> None:
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(200, text="Sitemap: https://www.au.bank.in/sitemap.xml")
    )
    respx.get("https://www.au.bank.in/sitemap.xml").mock(
        return_value=httpx.Response(302, headers={"location": "https://attacker.invalid/s.xml"})
    )
    external = respx.get("https://attacker.invalid/s.xml").mock(return_value=httpx.Response(200))

    report = discover_sitemaps(allowed_hosts={"www.au.bank.in"}, request_delay_seconds=0.0)
    assert external.call_count == 0
    assert report.sitemaps_processed == []
    assert report.skipped_sitemaps[0]["reason"] == (
        "sitemap_redirect_blocked:out_of_scope_domain"
    )


@respx.mock
def test_sitemap_rejects_unsafe_scheme_and_robots_external_redirect() -> None:
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(
            200,
            text="Sitemap: javascript:alert(1)\nSitemap: https://www.au.bank.in/sitemap.xml",
        )
    )
    respx.get("https://www.au.bank.in/sitemap.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP_PAGES_XML)
    )
    report = discover_sitemaps(allowed_hosts={"www.au.bank.in"}, request_delay_seconds=0.0)
    assert any(item["reason"] == "invalid_scheme" for item in report.skipped_sitemaps)


@respx.mock
def test_robots_external_redirect_fails_closed() -> None:
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(302, headers={"location": "http://attacker.invalid/robots.txt"})
    )
    external = respx.get("http://attacker.invalid/robots.txt").mock(return_value=httpx.Response(200))
    report = discover_sitemaps(allowed_hosts={"www.au.bank.in"}, request_delay_seconds=0.0)
    assert external.call_count == 0
    assert not report.robots.is_accessible


@respx.mock
def test_excluded_inventory_rejects_external_redirect(tmp_path: Path) -> None:
    inventory = tmp_path / "inventory.csv"
    inventory.write_text(
        "normalized_url,eligible,exclusion_reasons,robots_allowed\n"
        "https://www.au.bank.in/support/contact-us/help,false,excluded_by_scope,true\n",
        encoding="utf-8",
    )
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /")
    )
    respx.get("https://www.au.bank.in/support/contact-us/help").mock(
        return_value=httpx.Response(302, headers={"location": "https://attacker.invalid/help"})
    )
    external = respx.get("https://attacker.invalid/help").mock(return_value=httpx.Response(200))
    reviews = review_excluded_inventory_urls(
        inventory,
        request_delay_seconds=0.0,
        allowed_hosts={"www.au.bank.in"},
    )
    assert external.call_count == 0
    assert reviews[0].final_decision == "exclude"
    assert reviews[0].decision_reason == "unsafe_redirect_blocked"


@respx.mock
def test_local_sitemaps_complete_and_missing_child_detection(tmp_path: Path) -> None:
    sitemaps_dir = tmp_path / "sitemaps"
    sitemaps_dir.mkdir()

    # Local sitemap-index references 3 children; only 2 exist locally
    index_xml = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://www.au.bank.in/sitemap.xml</loc>
  </sitemap>
  <sitemap>
    <loc>https://www.au.bank.in/blog-sitemap.xml.gz</loc>
  </sitemap>
  <sitemap>
    <loc>https://www.au.bank.in/missing-products-sitemap.xml</loc>
  </sitemap>
</sitemapindex>
"""
    (sitemaps_dir / "sitemap-index.xml").write_text(index_xml, encoding="utf-8")
    (sitemaps_dir / "sitemap.xml").write_text(SITEMAP_PAGES_XML, encoding="utf-8")
    (sitemaps_dir / "blog-sitemap.xml.gz").write_bytes(
        gzip.compress(SITEMAP_BLOG_NS_XML.encode("utf-8"))
    )

    # Only robots.txt is mocked; any live sitemap HTTP call would fail respx
    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_FIXTURE)
    )

    report = discover_local_sitemaps(
        sitemaps_dir,
        base_url="https://www.au.bank.in/",
        user_agent="DHARA-EvidenceBot/0.1",
        allowed_hosts={"www.au.bank.in"},
    )

    assert report.summary["mode"] == "local"
    assert report.summary["discovery_complete"] is False
    assert report.summary["sitemaps"]["sitemaps_processed_count"] == 3
    kinds = {Path(s.local_file).name: s.kind for s in report.sitemaps_processed if s.local_file}
    assert kinds == {
        "sitemap-index.xml": "sitemapindex",
        "sitemap.xml": "urlset",
        "blog-sitemap.xml.gz": "urlset",
    }
    assert [m["url"] for m in report.missing_sitemaps] == [
        "https://www.au.bank.in/missing-products-sitemap.xml"
    ]

    # 7 + 3 = 10 raw URLs, 1 duplicate -> 9 unique
    assert report.total_discovered_urls == 10
    assert len(report.unique_urls) == 9

    missing_txt = tmp_path / "missing_sitemaps.txt"
    write_discovery_reports(
        report,
        inventory_csv_path=tmp_path / "inv.csv",
        summary_json_path=tmp_path / "sum.json",
        missing_sitemaps_path=missing_txt,
    )
    assert missing_txt.read_text(encoding="utf-8").strip() == (
        "https://www.au.bank.in/missing-products-sitemap.xml"
    )


@respx.mock
def test_exclusion_review_promotes_verified_public_and_keeps_uncertain_excluded(tmp_path: Path) -> None:
    inv_csv = tmp_path / "sitemap_inventory.csv"
    sum_json = tmp_path / "discovery_summary.json"
    rev_csv = tmp_path / "exclusion_review.csv"

    with inv_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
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
        sample_rows = [
            ("https://www.au.bank.in/", "true", "", "true"),
            ("https://www.au.bank.in/sample-homepage", "false", "robots_disallowed", "false"),
            ("https://www.au.bank.in/reset-password", "false", "authenticated_or_private_scope", "true"),
            ("https://www.au.bank.in/support/contact-us/retail/profile", "false", "authenticated_or_private_scope", "true"),
            ("https://www.au.bank.in/support/contact-us/retail/profile/personal-details/dob-update", "false", "authenticated_or_private_scope", "true"),
        ]
        for url, elig, reasons, r_allowed in sample_rows:
            writer.writerow(
                {
                    "normalized_url": url,
                    "original_url": url,
                    "alternate_urls": "",
                    "category": "html",
                    "resource_type": "html",
                    "is_blog": "false",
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

    sum_json.write_text(
        json.dumps(
            {
                "urls": {
                    "total_discovered_urls": 5,
                    "unique_urls_count": 5,
                    "unique_eligible_urls_count": 1,
                    "unique_excluded_urls_count": 4,
                    "eligible_category_counts": {
                        "html_non_blog": 1,
                        "blog": 0,
                        "html_total": 1,
                        "pdf": 0,
                        "asset": 0,
                    },
                    "exclusion_reason_counts": {
                        "authenticated_or_private_scope": 3,
                        "robots_disallowed": 1,
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    respx.get("https://www.au.bank.in/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /")
    )
    # Mock the permitted robots policy and 2 support URLs; sensitive/disallowed URLs are skipped.
    respx.get("https://www.au.bank.in/support/contact-us/retail/profile").mock(
        return_value=httpx.Response(200, text="<html><title>Profile Help</title><body>FAQ</body></html>")
    )
    respx.get("https://www.au.bank.in/support/contact-us/retail/profile/personal-details/dob-update").mock(
        return_value=httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="Just a moment...")
    )

    reviews = review_excluded_inventory_urls(
        inv_csv,
        request_delay_seconds=0.0,
        allowed_hosts={"www.au.bank.in"},
    )
    assert len(reviews) == 4
    by_url = {r.url: r for r in reviews}
    assert by_url["https://www.au.bank.in/sample-homepage"].final_decision == "exclude"
    assert by_url["https://www.au.bank.in/reset-password"].public_page_check == "skipped_sensitive_route"
    assert by_url["https://www.au.bank.in/support/contact-us/retail/profile"].final_decision == "include"
    assert by_url["https://www.au.bank.in/support/contact-us/retail/profile/personal-details/dob-update"].final_decision == "exclude"

    stats = write_exclusion_review_and_update_inventory(
        reviews,
        review_csv_path=rev_csv,
        inventory_csv_path=inv_csv,
        summary_json_path=sum_json,
    )
    assert stats["promoted_to_eligible_count"] == 1
    assert stats["final_eligible_count"] == 2
    assert stats["final_excluded_count"] == 3

    updated_summary = json.loads(sum_json.read_text(encoding="utf-8"))
    assert updated_summary["urls"]["unique_eligible_urls_count"] == 2
    assert updated_summary["urls"]["unique_excluded_urls_count"] == 3


