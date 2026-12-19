"""Offline regression tests for crawler response bounds and safe failure reasons."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path
import sys

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crawler.fetcher import fetch_url
from app.crawler.robots import RobotsDocument, fetch_robots_txt
from app.crawler.sitemap import discover_sitemaps, review_excluded_inventory_urls
from app.crawler.transport import ResponseTooLargeError, read_response_bounded, safe_transport_reason
from app.api.admin_routes import _safe_crawl_failure_reason


class _Chunks(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.closed = False
        self.consumed = 0

    def __iter__(self):
        for chunk in self.chunks:
            self.consumed += 1
            yield chunk

    def close(self) -> None:
        self.closed = True


def test_declared_oversize_is_rejected_and_response_closed() -> None:
    stream = _Chunks([b"unused"])
    response = httpx.Response(
        200,
        headers={"content-length": "9"},
        stream=stream,
        request=httpx.Request("GET", "https://example.test/"),
    )

    try:
        read_response_bounded(response, max_response_bytes=8)
    except ResponseTooLargeError:
        pass
    else:
        raise AssertionError("declared oversized body was accepted")

    assert stream.closed


def test_missing_and_misleading_lengths_enforce_actual_stream_bytes() -> None:
    for headers in ({}, {"content-length": "1"}, {"content-length": "malformed"}):
        stream = _Chunks([b"1234", b"5678", b"9"])
        response = httpx.Response(
            200,
            headers=headers,
            stream=stream,
            request=httpx.Request("GET", "https://example.test/"),
        )
        try:
            read_response_bounded(response, max_response_bytes=8)
        except ResponseTooLargeError:
            pass
        else:
            raise AssertionError(f"oversized stream accepted with headers {headers!r}")
        assert stream.closed


def test_stream_stops_after_bounded_chunk_exceeds_limit() -> None:
    stream = _Chunks([b"x" * 65_536, b"not-read"])
    response = httpx.Response(
        200,
        stream=stream,
        request=httpx.Request("GET", "https://example.test/"),
    )
    with pytest.raises(ResponseTooLargeError):
        read_response_bounded(response, max_response_bytes=8)
    assert stream.closed
    assert stream.consumed == 1


def test_in_limit_body_is_returned_and_stream_closed() -> None:
    stream = _Chunks([b"abc", b"de"])
    response = httpx.Response(
        200,
        stream=stream,
        request=httpx.Request("GET", "https://example.test/"),
    )
    assert read_response_bounded(response, max_response_bytes=5) == b"abcde"
    assert stream.closed


def test_gzip_decoded_body_is_limited_and_stream_closed() -> None:
    compressed = gzip.compress(b"x" * 10_000)
    assert len(compressed) < 100
    stream = _Chunks([compressed])
    response = httpx.Response(
        200,
        headers={
            "content-encoding": "gzip",
            "content-length": str(len(compressed)),
        },
        stream=stream,
        request=httpx.Request("GET", "https://example.test/"),
    )
    with pytest.raises(ResponseTooLargeError):
        read_response_bounded(response, max_response_bytes=100)
    assert stream.closed


def test_page_fetch_reports_safe_oversize_category() -> None:
    url = "https://www.au.bank.in/page?token=secret#private"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-length": "100"},
            stream=_Chunks([b"unused"]),
            request=request,
        )
    )
    with httpx.Client(transport=transport) as client:
        result = fetch_url(
            url,
            client=client,
            robots_doc=RobotsDocument(
                source_url="https://www.au.bank.in/robots.txt",
                final_url="https://www.au.bank.in/robots.txt",
                status_code=200,
                content_type="text/plain",
                raw_text="User-agent: *\nAllow: /",
            ),
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-test",
            max_retries=0,
            max_response_bytes=8,
        )

    assert result.outcome == "failed"
    assert result.reason == "response_too_large"
    assert "secret" not in (result.reason or "")
    assert "token" not in (result.reason or "")


def test_robots_oversize_and_transport_errors_are_sanitized() -> None:
    url = "https://www.au.bank.in/robots.txt?password=secret&key=secret"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-length": "99"},
            stream=_Chunks([b"unused"]),
            request=request,
        )
    )
    with httpx.Client(transport=transport) as client:
        doc = fetch_robots_txt(
            url,
            user_agent="DHARA-test",
            client=client,
            max_response_bytes=8,
        )
    assert doc.error == "response_too_large"
    assert "password" not in doc.error
    assert "secret" not in doc.error


def test_sitemap_fetch_rejects_oversized_stream() -> None:
    stream = _Chunks([b"x" * 65_536, b"not-read"])

    def response_for(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nAllow: /\nSitemap: https://www.au.bank.in/map.xml\n",
                request=request,
            )
        return httpx.Response(200, stream=stream, request=request)

    with httpx.Client(transport=httpx.MockTransport(response_for)) as client:
        report = discover_sitemaps(
            base_url="https://www.au.bank.in/",
            allowed_hosts={"www.au.bank.in"},
            request_delay_seconds=0,
            max_response_bytes=128,
            client=client,
        )

    assert report.sitemaps_processed[0].error == "response_too_large"
    assert stream.closed
    assert stream.consumed == 1


def test_rejected_sitemap_redirect_closes_response() -> None:
    stream = _Chunks([])

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nAllow: /\nSitemap: https://www.au.bank.in/map.xml\n",
                request=request,
            )
        return httpx.Response(
            302,
            headers={"location": "http://www.au.bank.in/insecure"},
            stream=stream,
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(route)) as client:
        report = discover_sitemaps(
            base_url="https://www.au.bank.in/",
            allowed_hosts={"www.au.bank.in"},
            request_delay_seconds=0,
            client=client,
        )
    assert report.skipped_sitemaps[0]["reason"] == "sitemap_redirect_blocked:invalid_scheme"
    assert stream.closed


def test_redirect_to_visited_sitemap_closes_final_response() -> None:
    visited_response_count = 0
    final_stream = _Chunks([])
    sitemap_xml = "<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'/>"

    def route(request: httpx.Request) -> httpx.Response:
        nonlocal visited_response_count
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text=(
                    "User-agent: *\nAllow: /\n"
                    "Sitemap: https://www.au.bank.in/visited.xml\n"
                    "Sitemap: https://www.au.bank.in/redirect.xml\n"
                ),
                request=request,
            )
        if request.url.path == "/redirect.xml":
            return httpx.Response(
                302,
                headers={"location": "/visited.xml"},
                request=request,
            )
        visited_response_count += 1
        stream = final_stream if visited_response_count == 2 else _Chunks([sitemap_xml.encode()])
        return httpx.Response(200, stream=stream, request=request)

    with httpx.Client(transport=httpx.MockTransport(route)) as client:
        report = discover_sitemaps(
            base_url="https://www.au.bank.in/",
            allowed_hosts={"www.au.bank.in"},
            request_delay_seconds=0,
            client=client,
        )
    assert any(
        item["reason"] == "redirect_to_already_visited_sitemap"
        for item in report.skipped_sitemaps
    )
    assert final_stream.closed


def test_exclusion_inventory_review_bounds_streamed_page(tmp_path: Path) -> None:
    inventory = tmp_path / "inventory.csv"
    with inventory.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["normalized_url", "eligible", "exclusion_reasons", "robots_allowed"],
        )
        writer.writeheader()
        writer.writerow({
            "normalized_url": "https://www.au.bank.in/support/contact-us/retail/help",
            "eligible": "false",
            "exclusion_reasons": "scope",
            "robots_allowed": "true",
        })

    stream = _Chunks([b"x" * 65_536, b"not-read"])

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="", request=request)
        return httpx.Response(200, stream=stream, request=request)

    transport = httpx.MockTransport(route)
    with httpx.Client(transport=transport) as client:
        result = review_excluded_inventory_urls(
            inventory,
            request_delay_seconds=0,
            max_response_bytes=8,
            allowed_hosts={"www.au.bank.in"},
            client=client,
        )

    assert result[0].public_page_check == "response_too_large"
    assert result[0].decision_reason == "response_too_large"
    assert stream.closed
    assert stream.consumed == 1


def _write_excluded_inventory(path: Path, url: str) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["normalized_url", "eligible", "exclusion_reasons", "robots_allowed"],
        )
        writer.writeheader()
        writer.writerow({
            "normalized_url": url,
            "eligible": "false",
            "exclusion_reasons": "scope",
            "robots_allowed": "true",
        })


@pytest.mark.parametrize(
    ("url", "allowed_hosts", "expected"),
    [
        ("http://www.au.bank.in/support/contact-us/help", {"www.au.bank.in"}, "invalid_url"),
        ("https://user:pass@www.au.bank.in/support/contact-us/help", {"www.au.bank.in"}, "invalid_url"),
        ("https://www.au.bank.in:8443/support/contact-us/help", {"www.au.bank.in"}, "invalid_url"),
        ("https://127.0.0.1/support/contact-us/help", {"127.0.0.1"}, "non_public_ip_address"),
        ("https://other.invalid/support/contact-us/help", {"www.au.bank.in"}, "out_of_scope_domain"),
        ("https://[malformed/support/contact-us/help", {"www.au.bank.in"}, "invalid_url"),
    ],
)
def test_invalid_inventory_initial_url_is_rejected_before_request(
    tmp_path: Path,
    url: str,
    allowed_hosts: set[str],
    expected: str,
) -> None:
    inventory = tmp_path / "inventory.csv"
    _write_excluded_inventory(inventory, url)
    requested: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text="ok", request=request)

    with httpx.Client(transport=httpx.MockTransport(record)) as client:
        result = review_excluded_inventory_urls(
            inventory,
            request_delay_seconds=0,
            allowed_hosts=allowed_hosts,
            client=client,
        )

    assert result[0].public_page_check == expected
    assert requested == []


@pytest.mark.parametrize("allowed_hosts", [None, set()])
def test_inventory_review_requires_explicit_nonempty_allowlist(
    tmp_path: Path,
    allowed_hosts: set[str] | None,
) -> None:
    inventory = tmp_path / "inventory.csv"
    _write_excluded_inventory(
        inventory,
        "https://www.au.bank.in/support/contact-us/help",
    )
    with pytest.raises(ValueError, match="allowed_hosts"):
        review_excluded_inventory_urls(inventory, allowed_hosts=allowed_hosts)


def test_inventory_redirect_chain_validates_each_hop_and_closes_rejections(
    tmp_path: Path,
) -> None:
    inventory = tmp_path / "inventory.csv"
    start_url = "https://www.au.bank.in/support/contact-us/help"
    _write_excluded_inventory(inventory, start_url)
    first_stream = _Chunks([])
    second_stream = _Chunks([])
    requested_paths: list[str] = []

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /", request=request)
        requested_paths.append(request.url.path)
        if request.url.path.endswith("/help"):
            return httpx.Response(
                302,
                headers={"location": "/support/contact-us/step-two"},
                stream=first_stream,
                request=request,
            )
        if request.url.path.endswith("/step-two"):
            return httpx.Response(
                302,
                headers={"location": "https://outside.invalid/steal"},
                stream=second_stream,
                request=request,
            )
        raise AssertionError("blocked redirect target was requested")

    with httpx.Client(transport=httpx.MockTransport(route)) as client:
        result = review_excluded_inventory_urls(
            inventory,
            request_delay_seconds=0,
            allowed_hosts={"www.au.bank.in"},
            client=client,
        )

    assert requested_paths == ["/support/contact-us/help", "/support/contact-us/step-two"]
    assert result[0].public_page_check == "error_unsafe_redirect"
    assert first_stream.closed and second_stream.closed


def test_rejected_inventory_redirect_closes_response(tmp_path: Path) -> None:
    inventory = tmp_path / "inventory.csv"
    _write_excluded_inventory(
        inventory,
        "https://www.au.bank.in/support/contact-us/help",
    )
    stream = _Chunks([])
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /", request=request)
        return httpx.Response(
            302,
            headers={"location": "http://www.au.bank.in/insecure"},
            stream=stream,
            request=request,
        )

    transport = httpx.MockTransport(route)
    with httpx.Client(transport=transport) as client:
        result = review_excluded_inventory_urls(
            inventory,
            request_delay_seconds=0,
            allowed_hosts={"www.au.bank.in"},
            client=client,
        )
    assert result[0].public_page_check == "error_unsafe_redirect"
    assert stream.closed


def test_malformed_robots_redirect_closes_response() -> None:
    stream = _Chunks([])
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            302,
            headers={"location": "https://[malformed"},
            stream=stream,
            request=request,
        )
    )
    with httpx.Client(transport=transport) as client:
        document = fetch_robots_txt(
            "https://www.au.bank.in/robots.txt",
            user_agent="DHARA-test",
            allowed_hosts={"www.au.bank.in"},
            client=client,
        )
    assert document.error == "invalid_redirect_url"
    assert stream.closed

    assert safe_transport_reason(httpx.ConnectTimeout("https://secret.invalid/?token=x")) == "timeout"
    assert safe_transport_reason(httpx.ConnectError("https://secret.invalid/?token=x")) == "connection_failed"


@pytest.mark.parametrize(
    ("exception_type", "expected"),
    [
        (httpx.ConnectTimeout, "timeout"),
        (httpx.ConnectError, "connection_failed"),
    ],
)
def test_fetch_transport_failure_reason_never_contains_sensitive_url(
    exception_type: type[httpx.HTTPError],
    expected: str,
) -> None:
    url = "https://www.au.bank.in/page?token=secret"

    def fail(request: httpx.Request) -> httpx.Response:
        raise exception_type(f"failed at https://user:password@internal.local/?token=secret")

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        result = fetch_url(
            url,
            client=client,
            robots_doc=RobotsDocument(
                source_url="https://www.au.bank.in/robots.txt",
                final_url="https://www.au.bank.in/robots.txt",
                status_code=200,
                content_type="text/plain",
                raw_text="User-agent: *\nAllow: /",
            ),
            allowed_hosts={"www.au.bank.in"},
            user_agent="DHARA-test",
            max_retries=0,
        )

    assert result.reason == expected
    assert "secret" not in result.reason
    assert "password" not in result.reason
    assert "internal.local" not in result.reason


def test_admin_failure_summary_hides_unrecognized_legacy_reason() -> None:
    raw_reason = "ConnectError: https://user:password@10.0.0.4/path?token=secret"
    result = _safe_crawl_failure_reason(raw_reason)
    assert result == "other_failure"
    assert all(value not in result for value in ("password", "10.0.0.4", "token", "secret"))
