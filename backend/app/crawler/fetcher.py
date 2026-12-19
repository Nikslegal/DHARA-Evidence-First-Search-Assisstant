"""Polite HTTP page fetcher with rate limiting, redirect scope checks, and retry handling."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import ipaddress
import time
from typing import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.crawler.robots import RobotsDocument
from app.crawler.sitemap import classify_url, evaluate_url_scope, normalize_url
from app.crawler.transport import (
    ResponseTooLargeError,
    configured_response_limit,
    read_response_bounded,
    safe_transport_reason,
)
from app.crawler.url_policy import validate_request_url
from app.schemas.crawl import FetchResult

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class PerHostRateLimiter:
    """Enforces a conservative minimum interval between requests to the same host."""

    def __init__(
        self,
        min_delay_seconds: float = 0.75,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.min_delay_seconds = max(0.0, min_delay_seconds)
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._last_request_by_host: dict[str, float] = {}

    def wait_for_host(self, host: str) -> None:
        """Sleep if needed to preserve the configured per-host request interval."""
        if self.min_delay_seconds <= 0:
            return
        last_ts = self._last_request_by_host.get(host)
        now = self._monotonic()
        if last_ts is not None:
            elapsed = now - last_ts
            remaining = self.min_delay_seconds - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_by_host[host] = self._monotonic()


def parse_retry_after_seconds(
    header_value: str | None,
    *,
    max_seconds: float = 60.0,
    now: datetime | None = None,
) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date), capped at max_seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None

    try:
        seconds = float(raw)
        return max(0.0, min(seconds, max_seconds))
    except ValueError:
        pass

    try:
        target_dt = parsedate_to_datetime(raw)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        current_dt = now or datetime.now(timezone.utc)
        delta = (target_dt - current_dt).total_seconds()
        return max(0.0, min(delta, max_seconds))
    except (TypeError, ValueError):
        return None


def _check_url_permitted(
    url: str,
    *,
    allowed_hosts: set[str],
    robots_doc: RobotsDocument,
    user_agent: str,
) -> tuple[bool, str]:
    """Validate URL against domain allowlist, public-only path scope, and robots.txt."""
    resource_type, _, _ = classify_url(url)
    eligible, reasons, _, _ = evaluate_url_scope(
        url,
        allowed_hosts=allowed_hosts,
        robots_doc=robots_doc,
        user_agent=user_agent,
        resource_type=resource_type,
    )
    if not eligible:
        return False, ";".join(reasons)
    return True, "permitted"


def _validate_redirect_target(current_url: str, location: str) -> tuple[str | None, str]:
    """Resolve and syntactically validate a redirect before scope or network checks."""
    try:
        if not location or any(
            ord(character) <= 0x20 or ord(character) == 0x7F
            for character in location
        ) or "\\" in location:
            return None, "invalid_redirect_url"

        location_parts = urlsplit(location)
        if location_parts.scheme and location_parts.scheme.lower() not in {"http", "https"}:
            return None, "invalid_scheme"
        if location_parts.scheme and not location_parts.netloc:
            return None, "invalid_redirect_url"
        if location.startswith("//") and not location_parts.netloc:
            return None, "invalid_redirect_url"
        if location_parts.netloc:
            location_parts.port

        target_url = urljoin(current_url, location)
        parts = urlsplit(target_url)
        scheme = parts.scheme.lower()
        hostname = parts.hostname
        if scheme not in {"http", "https"}:
            return None, "invalid_scheme"
        if not parts.netloc or not hostname or parts.username is not None or parts.password is not None:
            return None, "invalid_redirect_url"
        parts.port

        normalized_host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if normalized_host == "localhost" or normalized_host.endswith(".localhost"):
            return None, "non_public_host"
        try:
            address = ipaddress.ip_address(normalized_host)
        except ValueError:
            pass
        else:
            if not address.is_global:
                return None, "non_public_ip_address"

        return normalize_url(target_url), "permitted"
    except (UnicodeError, ValueError):
        return None, "invalid_redirect_url"


def fetch_url(
    url: str,
    *,
    client: httpx.Client,
    robots_doc: RobotsDocument,
    allowed_hosts: set[str],
    user_agent: str,
    rate_limiter: PerHostRateLimiter | None = None,
    max_retries: int = 3,
    backoff_base_seconds: float = 1.0,
    max_retry_after_seconds: float = 60.0,
    max_redirects: int = 5,
    max_response_bytes: int | None = None,
    etag: str | None = None,
    last_modified_header: str | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> FetchResult:
    """Politely fetch a single permitted URL with safe redirects, 429 Retry-After, and SHA-256."""
    max_response_bytes = configured_response_limit(max_response_bytes)
    raw_permitted, raw_reason = validate_request_url(
        url,
        allowed_hosts=allowed_hosts,
    )
    norm_requested = normalize_url(url)
    if not raw_permitted:
        return FetchResult(
            requested_url=norm_requested,
            final_url=norm_requested,
            outcome="skipped",
            reason=raw_reason,
            fetched_at=datetime.now(timezone.utc),
        )
    permitted, reason = _check_url_permitted(
        norm_requested,
        allowed_hosts=allowed_hosts,
        robots_doc=robots_doc,
        user_agent=user_agent,
    )
    if not permitted:
        return FetchResult(
            requested_url=norm_requested,
            final_url=norm_requested,
            outcome="skipped",
            reason=reason,
            fetched_at=datetime.now(timezone.utc),
        )

    headers: dict[str, str] = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.1",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified_header:
        headers["If-Modified-Since"] = last_modified_header

    retries_used = 0
    attempt = 0
    current_url = norm_requested

    while True:
        redirect_hops = 0
        current_url = norm_requested

        try:
            while True:
                host = (urlsplit(current_url).hostname or "").lower()
                if rate_limiter is not None:
                    rate_limiter.wait_for_host(host)

                request = client.build_request("GET", current_url, headers=headers)
                response = client.send(request, stream=True, follow_redirects=False)

                if response.is_redirect and "location" in response.headers:
                    redirect_hops += 1
                    if redirect_hops > max_redirects:
                        response.close()
                        return FetchResult(
                            requested_url=norm_requested,
                            final_url=current_url,
                            outcome="failed",
                            reason="too_many_redirects",
                            http_status=response.status_code,
                            retry_count=retries_used,
                            fetched_at=datetime.now(timezone.utc),
                        )

                    next_url, next_reason = _validate_redirect_target(
                        current_url,
                        response.headers["location"],
                    )
                    if next_url is None:
                        response.close()
                        return FetchResult(
                            requested_url=norm_requested,
                            final_url=current_url,
                            outcome="skipped",
                            reason=f"redirect_blocked:{next_reason}",
                            http_status=response.status_code,
                            retry_count=retries_used,
                            fetched_at=datetime.now(timezone.utc),
                        )
                    try:
                        next_ok, next_reason = _check_url_permitted(
                            next_url,
                            allowed_hosts=allowed_hosts,
                            robots_doc=robots_doc,
                            user_agent=user_agent,
                        )
                    except (UnicodeError, ValueError):
                        next_ok, next_reason = False, "invalid_redirect_url"
                    if not next_ok:
                        response.close()
                        return FetchResult(
                            requested_url=norm_requested,
                            final_url=next_url,
                            outcome="skipped",
                            reason=f"redirect_blocked:{next_reason}",
                            http_status=response.status_code,
                            retry_count=retries_used,
                            fetched_at=datetime.now(timezone.utc),
                        )
                    response.close()
                    current_url = next_url
                    continue
                break

            fetched_at = datetime.now(timezone.utc)
            content_type = response.headers.get("content-type")

            if response.status_code == 304:
                response.close()
                return FetchResult(
                    requested_url=norm_requested,
                    final_url=current_url,
                    outcome="skipped",
                    reason="http_304_not_modified",
                    http_status=304,
                    content_type=content_type,
                    etag=response.headers.get("etag") or etag,
                    last_modified_header=response.headers.get("last-modified") or last_modified_header,
                    retry_count=retries_used,
                    fetched_at=fetched_at,
                )

            if response.status_code == 403:
                cf_mitigated = response.headers.get("cf-mitigated", "").lower()
                fail_reason = (
                    "http_403_cf_mitigated_challenge" if cf_mitigated == "challenge" else "http_403"
                )
                response.close()
                return FetchResult(
                    requested_url=norm_requested,
                    final_url=current_url,
                    outcome="failed",
                    reason=fail_reason,
                    http_status=403,
                    content_type=content_type,
                    retry_count=retries_used,
                    fetched_at=fetched_at,
                )

            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt < max_retries:
                    retry_after = (
                        parse_retry_after_seconds(
                            response.headers.get("retry-after"),
                            max_seconds=max_retry_after_seconds,
                        )
                        if response.status_code == 429
                        else None
                    )
                    wait_seconds = (
                        retry_after
                        if retry_after is not None
                        else min(backoff_base_seconds * (2**attempt), max_retry_after_seconds)
                    )
                    attempt += 1
                    retries_used += 1
                    if wait_seconds > 0:
                        sleep_fn(wait_seconds)
                    response.close()
                    continue

                response.close()
                return FetchResult(
                    requested_url=norm_requested,
                    final_url=current_url,
                    outcome="failed",
                    reason=f"http_{response.status_code}_retries_exhausted",
                    http_status=response.status_code,
                    content_type=content_type,
                    retry_count=retries_used,
                    fetched_at=fetched_at,
                )

            if not (200 <= response.status_code < 300):
                response.close()
                return FetchResult(
                    requested_url=norm_requested,
                    final_url=current_url,
                    outcome="failed",
                    reason=f"http_{response.status_code}",
                    http_status=response.status_code,
                    content_type=content_type,
                    retry_count=retries_used,
                    fetched_at=fetched_at,
                )

            content_type = response.headers.get("content-type")
            raw_bytes = read_response_bounded(
                response,
                max_response_bytes=max_response_bytes,
            )
            content_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            return FetchResult(
                requested_url=norm_requested,
                final_url=current_url,
                outcome="fetched",
                reason="ok",
                http_status=response.status_code,
                content_type=content_type,
                content_bytes=raw_bytes,
                content_sha256=content_sha256,
                etag=response.headers.get("etag"),
                last_modified_header=response.headers.get("last-modified"),
                retry_count=retries_used,
                fetched_at=fetched_at,
            )

        except httpx.InvalidURL:
            return FetchResult(
                requested_url=norm_requested,
                final_url=current_url,
                outcome="failed",
                reason="invalid_redirect_url",
                retry_count=retries_used,
                fetched_at=datetime.now(timezone.utc),
            )
        except ResponseTooLargeError:
            return FetchResult(
                requested_url=norm_requested,
                final_url=current_url,
                outcome="failed",
                reason="response_too_large",
                retry_count=retries_used,
                fetched_at=datetime.now(timezone.utc),
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if isinstance(exc, httpx.RemoteProtocolError):
                return FetchResult(
                    requested_url=norm_requested,
                    final_url=current_url,
                    outcome="failed",
                    reason="invalid_response",
                    retry_count=retries_used,
                    fetched_at=datetime.now(timezone.utc),
                )
            if attempt < max_retries:
                wait_seconds = min(backoff_base_seconds * (2**attempt), max_retry_after_seconds)
                attempt += 1
                retries_used += 1
                if wait_seconds > 0:
                    sleep_fn(wait_seconds)
                continue

            return FetchResult(
                requested_url=norm_requested,
                final_url=current_url,
                outcome="failed",
                reason=safe_transport_reason(exc),
                retry_count=retries_used,
                fetched_at=datetime.now(timezone.utc),
            )
        except httpx.HTTPError as exc:
            return FetchResult(
                requested_url=norm_requested,
                final_url=current_url,
                outcome="failed",
                reason=safe_transport_reason(exc),
                retry_count=retries_used,
                fetched_at=datetime.now(timezone.utc),
            )
