"""Sitemap discovery, XML/gzip parsing, deduplication, and scope filtering."""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import gzip
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import httpx

from app.crawler.robots import RobotsDocument, evaluate_url_against_robots, fetch_robots_txt
from app.crawler.transport import (
    ResponseTooLargeError,
    configured_response_limit,
    read_response_bounded,
    safe_transport_reason,
)
from app.crawler.url_policy import has_private_or_auth_path, validate_request_url

_ASSET_EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".bmp",
    ".tiff",
    ".css",
    ".js",
    ".mjs",
    ".map",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".otf",
    ".mp4",
    ".mp3",
    ".avi",
    ".mov",
    ".wmv",
    ".webm",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".xml",
    ".json",
)

_PRIVATE_OR_AUTH_SEGMENTS = {
    "login",
    "signin",
    "sign-in",
    "logout",
    "signout",
    "sign-out",
    "netbanking",
    "internet-banking",
    "ibanking",
    "myaccount",
    "my-account",
    "customer-portal",
    "user-profile",
    "profile",
    "oauth",
    "oauth2",
    "sso",
    "auth",
    "forgot-password",
    "reset-password",
    "change-password",
    "otp",
    "mpin",
    "admin",
    "wp-admin",
    "cgi-bin",
}

_BLOG_PATH_RE = re.compile(r"(^|/)blogs?(/|$)")


@dataclass(frozen=True)
class RawSitemapEntry:
    """Single URL entry extracted from a sitemap <urlset>."""

    url: str
    lastmod: str | None
    sitemap_source: str
    changefreq: str | None = None
    priority: str | None = None


@dataclass
class ProcessedSitemapInfo:
    """Metadata recorded for each sitemap file fetched and inspected."""

    url: str
    final_url: str | None
    status_code: int | None
    kind: str
    depth: int
    entry_count: int
    child_sitemap_count: int
    content_type: str | None
    was_gzipped: bool
    content_sha256: str | None = None
    local_file: str | None = None
    error: str | None = None


@dataclass
class DiscoveredUrlRecord:
    """Deduplicated URL entry with provenance, classification, and scope status."""

    normalized_url: str
    original_url: str
    alternate_urls: list[str] = field(default_factory=list)
    lastmod: str | None = None
    sitemap_source: str = ""
    sitemap_sources: list[str] = field(default_factory=list)
    occurrence_count: int = 1
    resource_type: str = "html"
    is_blog: bool = False
    category: str = "html"
    host: str = ""
    eligible: bool = True
    exclusion_reasons: list[str] = field(default_factory=list)
    robots_allowed: bool = True
    robots_matched_rule: str | None = None


@dataclass
class DiscoveryReport:
    """Complete result of robots.txt + recursive sitemap discovery."""

    base_url: str
    robots_url: str
    discovered_at: str
    robots: RobotsDocument
    seed_sitemaps: list[str]
    sitemaps_processed: list[ProcessedSitemapInfo]
    skipped_sitemaps: list[dict[str, Any]]
    total_discovered_urls: int
    unique_urls: list[DiscoveredUrlRecord]
    summary: dict[str, Any]
    missing_sitemaps: list[dict[str, str]] = field(default_factory=list)


def _local_name(tag: str) -> str:
    """Strip any XML namespace URI from an ElementTree tag name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def normalize_url(url: str) -> str:
    """Normalize scheme, host, default port, empty path, and fragment for deduplication."""
    raw = url.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
        if parts.username is not None or parts.password is not None:
            return raw.split("#", 1)[0]
    except ValueError:
        # Preserve malformed input for the scope validator to reject safely.
        return raw.split("#", 1)[0]
    scheme = parts.scheme.lower()
    hostname = (parts.hostname or "").lower()

    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def decompress_if_gzip(
    raw_bytes: bytes,
    *,
    url: str = "",
    content_type: str | None = None,
) -> tuple[bytes, bool]:
    """Decompress gzip-compressed sitemap bytes if gzip magic header is present."""
    if raw_bytes.startswith(b"\x1f\x8b"):
        return gzip.decompress(raw_bytes), True

    # If the URL ends in .gz or content-type indicates gzip, httpx may already have
    # transparently decoded Content-Encoding: gzip, so only report gzip if magic matched.
    _ = url, content_type
    return raw_bytes, False


def parse_sitemap_xml(
    xml_bytes: bytes,
    *,
    sitemap_url: str,
) -> tuple[str, list[str], list[RawSitemapEntry]]:
    """Parse sitemapindex or urlset XML bytes supporting namespaces."""
    cleaned = xml_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not cleaned:
        raise ValueError(f"Empty sitemap document: {sitemap_url}")

    root = ET.fromstring(cleaned)
    root_name = _local_name(root.tag)

    if root_name == "sitemapindex":
        child_sitemaps: list[str] = []
        for elem in root:
            if _local_name(elem.tag) != "sitemap":
                continue
            loc = _find_child_text(elem, "loc")
            if loc:
                child_sitemaps.append(urljoin(sitemap_url, loc))
        return "sitemapindex", child_sitemaps, []

    if root_name == "urlset":
        entries: list[RawSitemapEntry] = []
        for elem in root:
            if _local_name(elem.tag) != "url":
                continue
            loc = _find_child_text(elem, "loc")
            if not loc:
                continue
            entries.append(
                RawSitemapEntry(
                    url=loc,
                    lastmod=_find_child_text(elem, "lastmod"),
                    sitemap_source=sitemap_url,
                    changefreq=_find_child_text(elem, "changefreq"),
                    priority=_find_child_text(elem, "priority"),
                )
            )
        return "urlset", [], entries

    raise ValueError(f"Unsupported sitemap root element '<{root_name}>' in {sitemap_url}")


def _find_child_text(parent: ET.Element, target_local_name: str) -> str | None:
    """Return stripped text of the first direct child matching local XML tag name."""
    for child in parent:
        if _local_name(child.tag) == target_local_name and child.text:
            text = child.text.strip()
            if text:
                return text
    return None


def classify_url(url: str) -> tuple[str, bool, str]:
    """Classify URL into (resource_type, is_blog, category)."""
    try:
        path_lower = urlsplit(url).path.lower()
    except ValueError:
        return "asset", False, "asset"

    if path_lower.endswith(".pdf"):
        return "pdf", False, "pdf"

    if path_lower.endswith(_ASSET_EXTENSIONS):
        return "asset", False, "asset"

    if _BLOG_PATH_RE.search(path_lower):
        return "html", True, "blog"

    return "html", False, "html"


def _has_private_or_auth_segment(url: str) -> bool:
    """Return True if any URL path segment matches known authenticated/private routes."""
    path = urlsplit(url).path.lower()
    segments = [seg for seg in path.split("/") if seg]
    return any(seg in _PRIVATE_OR_AUTH_SEGMENTS for seg in segments)


def evaluate_url_scope(
    url: str,
    *,
    allowed_hosts: set[str],
    robots_doc: RobotsDocument,
    user_agent: str,
    resource_type: str,
) -> tuple[bool, list[str], bool, str | None]:
    """Check scheme, domain allowlist, public-only scope, asset type, and robots rules."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False, ["invalid_url"], False, None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    reasons: list[str] = []

    if scheme not in {"http", "https"}:
        reasons.append("invalid_scheme")

    if host not in allowed_hosts:
        reasons.append("out_of_scope_domain")
    valid_authority, authority_reason = validate_request_url(url, allowed_hosts=allowed_hosts)
    if not valid_authority and authority_reason not in reasons:
        reasons.append(authority_reason)

    if _has_private_or_auth_segment(url):
        reasons.append("authenticated_or_private_scope")

    if resource_type == "asset":
        reasons.append("non_document_asset")

    robots_eval = evaluate_url_against_robots(url, robots_doc, user_agent)
    if not robots_eval.allowed:
        reasons.append(robots_eval.reason)

    return len(reasons) == 0, reasons, robots_eval.allowed, robots_eval.matched_rule


def _is_public_hostname(hostname: str | None) -> bool:
    """Reject literal private addresses and local-only hostnames before requests."""
    normalized = (hostname or "").rstrip(".").lower()
    if not normalized or normalized == "localhost" or normalized.endswith((".localhost", ".local")):
        return False
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return True
    return address.is_global


def _merge_url_entries(
    raw_entries: list[RawSitemapEntry],
    *,
    allowed_hosts: set[str],
    robots_doc: RobotsDocument,
    user_agent: str,
) -> list[DiscoveredUrlRecord]:
    """Deduplicate discovered URLs on normalized_url while preserving provenance."""
    records_by_norm: dict[str, DiscoveredUrlRecord] = {}

    for entry in raw_entries:
        norm = normalize_url(entry.url)
        existing = records_by_norm.get(norm)
        if existing is None:
            resource_type, is_blog, category = classify_url(norm)
            host = (urlsplit(norm).hostname or "").lower()
            eligible, exclusion_reasons, robots_allowed, robots_rule = evaluate_url_scope(
                norm,
                allowed_hosts=allowed_hosts,
                robots_doc=robots_doc,
                user_agent=user_agent,
                resource_type=resource_type,
            )
            records_by_norm[norm] = DiscoveredUrlRecord(
                normalized_url=norm,
                original_url=entry.url,
                alternate_urls=[],
                lastmod=entry.lastmod,
                sitemap_source=entry.sitemap_source,
                sitemap_sources=[entry.sitemap_source],
                occurrence_count=1,
                resource_type=resource_type,
                is_blog=is_blog,
                category=category,
                host=host,
                eligible=eligible,
                exclusion_reasons=exclusion_reasons,
                robots_allowed=robots_allowed,
                robots_matched_rule=robots_rule,
            )
            continue

        existing.occurrence_count += 1
        if entry.url != existing.original_url and entry.url not in existing.alternate_urls:
            existing.alternate_urls.append(entry.url)
        if entry.sitemap_source not in existing.sitemap_sources:
            existing.sitemap_sources.append(entry.sitemap_source)
        if entry.lastmod and (existing.lastmod is None or entry.lastmod > existing.lastmod):
            existing.lastmod = entry.lastmod

    return list(records_by_norm.values())


def _build_summary(
    *,
    mode: str,
    base_url: str,
    robots: RobotsDocument,
    user_agent: str,
    seed_sitemaps: list[str],
    sitemaps_processed: list[ProcessedSitemapInfo],
    skipped_sitemaps: list[dict[str, Any]],
    missing_sitemaps: list[dict[str, str]],
    total_discovered_urls: int,
    unique_urls: list[DiscoveredUrlRecord],
) -> dict[str, Any]:
    """Compile verifiable discovery metrics without extrapolating or fabricating data."""
    eligible_records = [r for r in unique_urls if r.eligible]
    excluded_records = [r for r in unique_urls if not r.eligible]

    all_cat = Counter(r.category for r in unique_urls)
    eligible_cat = Counter(r.category for r in eligible_records)

    exclusion_reasons = Counter()
    for record in excluded_records:
        for reason in record.exclusion_reasons:
            exclusion_reasons[reason] += 1

    robots_groups = [
        {
            "user_agents": group.user_agents,
            "allow_count": len(group.allow),
            "disallow_count": len(group.disallow),
            "allow_rules": group.allow,
            "disallow_rules": group.disallow,
            "crawl_delay": group.crawl_delay,
        }
        for group in robots.groups
    ]

    failed_count = sum(1 for s in sitemaps_processed if s.error is not None)
    discovery_complete = (
        len(sitemaps_processed) > 0
        and failed_count == 0
        and len(missing_sitemaps) == 0
    )

    return {
        "mode": mode,
        "discovery_complete": discovery_complete,
        "base_url": base_url,
        "user_agent": user_agent,
        "robots": {
            "url": robots.source_url,
            "final_url": robots.final_url,
            "status_code": robots.status_code,
            "accessible": robots.is_accessible,
            "content_type": robots.content_type,
            "error": robots.error,
            "user_agent_groups_count": len(robots_groups),
            "user_agent_groups": robots_groups,
            "sitemap_directives": robots.sitemaps,
        },
        "sitemaps": {
            "seed_sitemap_urls": seed_sitemaps,
            "sitemaps_processed_count": len(sitemaps_processed),
            "sitemaps_succeeded_count": sum(1 for s in sitemaps_processed if s.error is None),
            "sitemaps_failed_count": failed_count,
            "skipped_sitemaps_count": len(skipped_sitemaps),
            "skipped_sitemaps": skipped_sitemaps,
            "missing_sitemaps_count": len(missing_sitemaps),
            "missing_sitemaps": missing_sitemaps,
            "processed_details": [asdict(s) for s in sitemaps_processed],
        },
        "urls": {
            "total_discovered_urls": total_discovered_urls,
            "duplicate_entries_removed": total_discovered_urls - len(unique_urls),
            "unique_urls_count": len(unique_urls),
            "unique_eligible_urls_count": len(eligible_records),
            "unique_excluded_urls_count": len(excluded_records),
            "all_unique_category_counts": {
                "html_non_blog": all_cat.get("html", 0),
                "blog": all_cat.get("blog", 0),
                "html_total": all_cat.get("html", 0) + all_cat.get("blog", 0),
                "pdf": all_cat.get("pdf", 0),
                "asset": all_cat.get("asset", 0),
            },
            "eligible_category_counts": {
                "html_non_blog": eligible_cat.get("html", 0),
                "blog": eligible_cat.get("blog", 0),
                "html_total": eligible_cat.get("html", 0) + eligible_cat.get("blog", 0),
                "pdf": eligible_cat.get("pdf", 0),
                "asset": eligible_cat.get("asset", 0),
            },
            "exclusion_reason_counts": dict(sorted(exclusion_reasons.items())),
        },
    }


def discover_sitemaps(
    base_url: str = "https://www.au.bank.in/",
    *,
    user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)",
    allowed_hosts: set[str] | None = None,
    timeout: float = 20.0,
    request_delay_seconds: float = 0.25,
    max_sitemaps: int = 250,
    max_depth: int = 10,
    max_response_bytes: int | None = None,
    client: httpx.Client | None = None,
) -> DiscoveryReport:
    """Fetch robots.txt and recursively inspect all declared sitemaps."""
    max_response_bytes = configured_response_limit(max_response_bytes)
    parsed_base = urlsplit(base_url)
    base_host = (parsed_base.hostname or "").lower()
    effective_allowed_hosts = {h.lower() for h in (allowed_hosts or {base_host})}
    base_permitted, base_reason = validate_request_url(
        base_url, allowed_hosts=effective_allowed_hosts
    )
    if base_permitted and has_private_or_auth_path(base_url):
        base_permitted, base_reason = False, "authenticated_or_private_scope"
    if base_permitted and not _is_public_hostname(parsed_base.hostname):
        base_permitted, base_reason = False, "non_public_host"
    if not base_permitted:
        raise ValueError(f"base_url_{base_reason}")
    robots_url = urljoin(f"{parsed_base.scheme}://{parsed_base.netloc}/", "robots.txt")

    headers = {
        "User-Agent": user_agent,
        "Accept": "application/xml,text/xml,application/x-gzip,text/plain;q=0.8,*/*;q=0.1",
    }
    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers=headers,
    )

    try:
        robots_doc = fetch_robots_txt(
            robots_url,
            user_agent=user_agent,
            timeout=timeout,
            client=active_client,
            allowed_hosts=effective_allowed_hosts,
            max_response_bytes=max_response_bytes,
        )
        seed_sitemaps = list(robots_doc.sitemaps)

        sitemaps_processed: list[ProcessedSitemapInfo] = []
        skipped_sitemaps: list[dict[str, Any]] = []
        raw_entries: list[RawSitemapEntry] = []

        visited_sitemap_urls: set[str] = set()
        seen_content_hashes: dict[str, str] = {}
        queue: list[tuple[str, int]] = [(url, 0) for url in seed_sitemaps]

        while queue:
            sitemap_url, depth = queue.pop(0)
            raw_sitemap_permitted, raw_sitemap_reason = validate_request_url(
                sitemap_url, allowed_hosts=effective_allowed_hosts
            )
            if raw_sitemap_permitted and has_private_or_auth_path(sitemap_url):
                raw_sitemap_permitted = False
                raw_sitemap_reason = "authenticated_or_private_scope"
            if raw_sitemap_permitted and not _is_public_hostname(urlsplit(sitemap_url).hostname):
                raw_sitemap_permitted = False
                raw_sitemap_reason = "non_public_host"
            if not raw_sitemap_permitted:
                skipped_sitemaps.append(
                    {"url": sitemap_url, "depth": depth, "reason": raw_sitemap_reason}
                )
                continue
            norm_sitemap = normalize_url(sitemap_url)

            if norm_sitemap in visited_sitemap_urls:
                skipped_sitemaps.append(
                    {"url": sitemap_url, "depth": depth, "reason": "duplicate_sitemap_url"}
                )
                continue

            if depth > max_depth:
                skipped_sitemaps.append(
                    {"url": sitemap_url, "depth": depth, "reason": "max_depth_exceeded"}
                )
                continue

            if len(sitemaps_processed) >= max_sitemaps:
                skipped_sitemaps.append(
                    {"url": sitemap_url, "depth": depth, "reason": "max_sitemaps_limit_reached"}
                )
                continue

            sitemap_permitted, sitemap_reason = validate_request_url(
                norm_sitemap, allowed_hosts=effective_allowed_hosts
            )
            if sitemap_permitted and has_private_or_auth_path(norm_sitemap):
                sitemap_permitted = False
                sitemap_reason = "authenticated_or_private_scope"
            if not sitemap_permitted:
                skipped_sitemaps.append(
                    {"url": sitemap_url, "depth": depth, "reason": sitemap_reason}
                )
                continue

            visited_sitemap_urls.add(norm_sitemap)

            if sitemaps_processed and request_delay_seconds > 0:
                time.sleep(request_delay_seconds)

            response: httpx.Response | None = None
            try:
                current_url = norm_sitemap
                redirect_hops = 0
                while True:
                    request = active_client.build_request("GET", current_url, headers=headers)
                    response = active_client.send(request, stream=True, follow_redirects=False)
                    if response.is_redirect and "location" in response.headers:
                        redirect_hops += 1
                        if redirect_hops > 5:
                            response.close()
                            skipped_sitemaps.append(
                                {"url": sitemap_url, "reason": "too_many_redirects"}
                            )
                            response = None
                            break
                        next_url = urljoin(current_url, response.headers["location"])
                        redirect_ok, redirect_reason = validate_request_url(
                            next_url, allowed_hosts=effective_allowed_hosts
                        )
                        if redirect_ok and has_private_or_auth_path(next_url):
                            redirect_ok, redirect_reason = False, "authenticated_or_private_scope"
                        if redirect_ok:
                            normalized_next = normalize_url(next_url)
                            next_parts = urlsplit(normalized_next)
                            next_host = (next_parts.hostname or "").lower()
                            if next_parts.scheme.lower() != "https":
                                redirect_ok, redirect_reason = False, "invalid_scheme"
                            elif next_host not in effective_allowed_hosts:
                                redirect_ok, redirect_reason = False, "out_of_scope_domain"
                            elif not _is_public_hostname(next_parts.hostname):
                                redirect_ok, redirect_reason = False, "non_public_host"
                        if redirect_ok:
                            redirect_ok, redirect_reason = _validate_inventory_review_url(
                                normalized_next,
                                allowed_hosts=_normalize_allowed_inventory_hosts(
                                    effective_allowed_hosts
                                ),
                            )
                        if redirect_ok:
                            redirect_ok, reasons, _, _ = evaluate_url_scope(
                                normalized_next,
                                allowed_hosts=effective_allowed_hosts,
                                robots_doc=robots_doc,
                                user_agent=user_agent,
                                resource_type="html",
                            )
                            if not redirect_ok:
                                redirect_reason = ";".join(reasons)
                        if not redirect_ok:
                            response.close()
                            skipped_sitemaps.append(
                                {
                                    "url": sitemap_url,
                                    "final_url": next_url,
                                    "depth": depth,
                                    "reason": f"sitemap_redirect_blocked:{redirect_reason}",
                                }
                            )
                            response = None
                            break
                        response.close()
                        current_url = normalized_next
                        continue
                    break
                if response is None:
                    continue
                final_url = current_url
                final_norm = normalize_url(final_url)
                if final_norm != norm_sitemap:
                    if final_norm in visited_sitemap_urls:
                        response.close()
                        response = None
                        skipped_sitemaps.append(
                            {
                                "url": sitemap_url,
                                "final_url": final_url,
                                "depth": depth,
                                "reason": "redirect_to_already_visited_sitemap",
                            }
                        )
                        continue
                    visited_sitemap_urls.add(final_norm)

                content_type = response.headers.get("content-type")
                if not (200 <= response.status_code < 300):
                    response.close()
                    sitemaps_processed.append(
                        ProcessedSitemapInfo(
                            url=sitemap_url,
                            final_url=final_url,
                            status_code=response.status_code,
                            kind="error",
                            depth=depth,
                            entry_count=0,
                            child_sitemap_count=0,
                            content_type=content_type,
                            was_gzipped=False,
                            error=f"HTTP {response.status_code}",
                        )
                    )
                    continue

                xml_bytes, was_gzipped = decompress_if_gzip(
                    read_response_bounded(
                        response,
                        max_response_bytes=max_response_bytes,
                    ),
                    url=final_url,
                    content_type=content_type,
                )
                content_hash = hashlib.sha256(xml_bytes).hexdigest()

                if content_hash in seen_content_hashes:
                    skipped_sitemaps.append(
                        {
                            "url": sitemap_url,
                            "depth": depth,
                            "reason": "duplicate_sitemap_content",
                            "duplicate_of": seen_content_hashes[content_hash],
                        }
                    )
                    continue
                seen_content_hashes[content_hash] = sitemap_url

                kind, child_sitemaps, entries = parse_sitemap_xml(
                    xml_bytes,
                    sitemap_url=final_url,
                )
                sitemaps_processed.append(
                    ProcessedSitemapInfo(
                        url=sitemap_url,
                        final_url=final_url,
                        status_code=response.status_code,
                        kind=kind,
                        depth=depth,
                        entry_count=len(entries),
                        child_sitemap_count=len(child_sitemaps),
                        content_type=content_type,
                        was_gzipped=was_gzipped,
                        content_sha256=content_hash,
                    )
                )

                if kind == "sitemapindex":
                    for child_url in child_sitemaps:
                        queue.append((child_url, depth + 1))
                else:
                    raw_entries.extend(entries)

            except ResponseTooLargeError:
                failure_reason = "response_too_large"
            except httpx.HTTPError as exc:
                failure_reason = safe_transport_reason(exc)
            except (ET.ParseError, ValueError, OSError):
                failure_reason = "invalid_sitemap"
            else:
                failure_reason = None
            finally:
                if response is not None:
                    response.close()
            if failure_reason is not None:
                sitemaps_processed.append(
                    ProcessedSitemapInfo(
                        url=sitemap_url,
                        final_url=None,
                        status_code=None,
                        kind="error",
                        depth=depth,
                        entry_count=0,
                        child_sitemap_count=0,
                        content_type=None,
                        was_gzipped=False,
                        error=failure_reason,
                    )
                )

        unique_urls = _merge_url_entries(
            raw_entries,
            allowed_hosts=effective_allowed_hosts,
            robots_doc=robots_doc,
            user_agent=user_agent,
        )
        discovered_at = datetime.now(timezone.utc).isoformat()
        summary = _build_summary(
            mode="live",
            base_url=base_url,
            robots=robots_doc,
            user_agent=user_agent,
            seed_sitemaps=seed_sitemaps,
            sitemaps_processed=sitemaps_processed,
            skipped_sitemaps=skipped_sitemaps,
            missing_sitemaps=[],
            total_discovered_urls=len(raw_entries),
            unique_urls=unique_urls,
        )
        summary["discovered_at"] = discovered_at

        return DiscoveryReport(
            base_url=base_url,
            robots_url=robots_url,
            discovered_at=discovered_at,
            robots=robots_doc,
            seed_sitemaps=seed_sitemaps,
            sitemaps_processed=sitemaps_processed,
            skipped_sitemaps=skipped_sitemaps,
            total_discovered_urls=len(raw_entries),
            unique_urls=unique_urls,
            summary=summary,
            missing_sitemaps=[],
        )
    finally:
        if owns_client:
            active_client.close()


def _resolve_local_sitemap_path(sitemaps_dir: Path, child_url: str) -> Path | None:
    """Resolve a referenced child sitemap URL to a local file inside sitemaps_dir."""
    rel_path = urlsplit(child_url).path.lstrip("/")
    if rel_path:
        candidate = (sitemaps_dir / rel_path).resolve()
        try:
            candidate.relative_to(sitemaps_dir.resolve())
        except ValueError:
            candidate = None
        if candidate is not None and candidate.is_file():
            return candidate

    basename = Path(rel_path).name if rel_path else ""
    if basename:
        direct = sitemaps_dir / basename
        if direct.is_file():
            return direct
    return None


def _discover_local_sitemap_files(sitemaps_dir: Path) -> list[Path]:
    """Return sorted local .xml and .xml.gz/.gz sitemap files in sitemaps_dir."""
    if not sitemaps_dir.exists():
        return []
    files = [
        path
        for path in sorted(sitemaps_dir.rglob("*"))
        if path.is_file()
        and (
            path.name.lower().endswith(".xml")
            or path.name.lower().endswith(".xml.gz")
            or path.name.lower().endswith(".gz")
        )
    ]
    return files


def discover_local_sitemaps(
    sitemaps_dir: Path,
    *,
    base_url: str = "https://www.au.bank.in/",
    user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)",
    allowed_hosts: set[str] | None = None,
    robots_doc: RobotsDocument | None = None,
    robots_file: Path | None = None,
    fetch_robots: bool = True,
    timeout: float = 20.0,
    client: httpx.Client | None = None,
) -> DiscoveryReport:
    """Inspect local XML/gzip sitemaps without requesting live sitemap URLs."""
    from app.crawler.robots import parse_robots_txt

    parsed_base = urlsplit(base_url)
    base_host = (parsed_base.hostname or "").lower()
    effective_allowed_hosts = {h.lower() for h in (allowed_hosts or {base_host})}
    robots_url = urljoin(f"{parsed_base.scheme}://{parsed_base.netloc}/", "robots.txt")

    if robots_doc is not None:
        effective_robots = robots_doc
    elif robots_file is not None and robots_file.is_file():
        effective_robots = parse_robots_txt(
            robots_file.read_text(encoding="utf-8"),
            source_url=str(robots_file),
            final_url=str(robots_file),
            status_code=200,
        )
    elif (sitemaps_dir / "robots.txt").is_file():
        local_robots = sitemaps_dir / "robots.txt"
        effective_robots = parse_robots_txt(
            local_robots.read_text(encoding="utf-8"),
            source_url=str(local_robots),
            final_url=str(local_robots),
            status_code=200,
        )
    elif fetch_robots:
        effective_robots = fetch_robots_txt(
            robots_url,
            user_agent=user_agent,
            timeout=timeout,
            client=client,
            allowed_hosts=effective_allowed_hosts,
        )
    else:
        effective_robots = RobotsDocument(
            source_url=robots_url,
            final_url=robots_url,
            status_code=None,
            content_type=None,
            raw_text="",
            error="robots_not_loaded",
        )

    local_files = _discover_local_sitemap_files(sitemaps_dir)
    base_origin = f"{parsed_base.scheme}://{parsed_base.netloc}/"

    sitemaps_processed: list[ProcessedSitemapInfo] = []
    skipped_sitemaps: list[dict[str, Any]] = []
    missing_sitemaps: list[dict[str, str]] = []
    missing_seen: set[str] = set()
    raw_entries: list[RawSitemapEntry] = []
    seen_content_hashes: dict[str, str] = {}
    parsed_by_resolved_path: dict[Path, ProcessedSitemapInfo] = {}
    child_refs_by_parent: list[tuple[str, str]] = []

    for file_path in local_files:
        resolved = file_path.resolve()
        if resolved in parsed_by_resolved_path:
            continue

        rel_posix = file_path.relative_to(sitemaps_dir).as_posix()
        logical_url = urljoin(base_origin, rel_posix)

        try:
            raw_bytes = file_path.read_bytes()
            xml_bytes, was_gzipped = decompress_if_gzip(raw_bytes, url=file_path.name)
            content_hash = hashlib.sha256(xml_bytes).hexdigest()

            if content_hash in seen_content_hashes:
                skipped_sitemaps.append(
                    {
                        "url": logical_url,
                        "local_file": str(file_path),
                        "reason": "duplicate_sitemap_content",
                        "duplicate_of": seen_content_hashes[content_hash],
                    }
                )
                continue
            seen_content_hashes[content_hash] = logical_url

            kind, child_sitemaps, entries = parse_sitemap_xml(
                xml_bytes,
                sitemap_url=logical_url,
            )
            info = ProcessedSitemapInfo(
                url=logical_url,
                final_url=logical_url,
                status_code=None,
                kind=kind,
                depth=0,
                entry_count=len(entries),
                child_sitemap_count=len(child_sitemaps),
                content_type="application/xml",
                was_gzipped=was_gzipped,
                content_sha256=content_hash,
                local_file=str(file_path),
            )
            parsed_by_resolved_path[resolved] = info
            sitemaps_processed.append(info)

            if kind == "sitemapindex":
                for child_url in child_sitemaps:
                    child_refs_by_parent.append((logical_url, child_url))
            else:
                raw_entries.extend(entries)
        except (ET.ParseError, ValueError, OSError, gzip.BadGzipFile) as exc:
            info = ProcessedSitemapInfo(
                url=logical_url,
                final_url=logical_url,
                status_code=None,
                kind="error",
                depth=0,
                entry_count=0,
                child_sitemap_count=0,
                content_type=None,
                was_gzipped=False,
                local_file=str(file_path),
                error=f"{type(exc).__name__}: {exc}",
            )
            parsed_by_resolved_path[resolved] = info
            sitemaps_processed.append(info)

    for parent_url, child_url in child_refs_by_parent:
        matched_file = _resolve_local_sitemap_path(sitemaps_dir, child_url)
        if matched_file is not None:
            resolved_child = matched_file.resolve()
            if resolved_child in parsed_by_resolved_path:
                parsed_by_resolved_path[resolved_child].depth = max(
                    parsed_by_resolved_path[resolved_child].depth, 1
                )
            continue

        norm_child = normalize_url(child_url)
        if norm_child not in missing_seen:
            missing_seen.add(norm_child)
            missing_sitemaps.append(
                {
                    "url": child_url,
                    "referenced_by": parent_url,
                }
            )

    unique_urls = _merge_url_entries(
        raw_entries,
        allowed_hosts=effective_allowed_hosts,
        robots_doc=effective_robots,
        user_agent=user_agent,
    )
    discovered_at = datetime.now(timezone.utc).isoformat()
    seed_sitemaps = [s.url for s in sitemaps_processed]
    summary = _build_summary(
        mode="local",
        base_url=base_url,
        robots=effective_robots,
        user_agent=user_agent,
        seed_sitemaps=seed_sitemaps,
        sitemaps_processed=sitemaps_processed,
        skipped_sitemaps=skipped_sitemaps,
        missing_sitemaps=missing_sitemaps,
        total_discovered_urls=len(raw_entries),
        unique_urls=unique_urls,
    )
    summary["local_sitemaps_dir"] = str(sitemaps_dir)
    summary["discovered_at"] = discovered_at

    return DiscoveryReport(
        base_url=base_url,
        robots_url=robots_url,
        discovered_at=discovered_at,
        robots=effective_robots,
        seed_sitemaps=seed_sitemaps,
        sitemaps_processed=sitemaps_processed,
        skipped_sitemaps=skipped_sitemaps,
        total_discovered_urls=len(raw_entries),
        unique_urls=unique_urls,
        summary=summary,
        missing_sitemaps=missing_sitemaps,
    )


def write_discovery_reports(
    report: DiscoveryReport,
    *,
    inventory_csv_path: Path,
    summary_json_path: Path,
    missing_sitemaps_path: Path | None = None,
) -> None:
    """Persist deduplicated URL inventory CSV, summary JSON, and optional missing sitemaps list."""
    inventory_csv_path.parent.mkdir(parents=True, exist_ok=True)
    summary_json_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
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
    ]
    with inventory_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in report.unique_urls:
            writer.writerow(
                {
                    "normalized_url": record.normalized_url,
                    "original_url": record.original_url,
                    "alternate_urls": ";".join(record.alternate_urls),
                    "category": record.category,
                    "resource_type": record.resource_type,
                    "is_blog": str(record.is_blog).lower(),
                    "host": record.host,
                    "lastmod": record.lastmod or "",
                    "sitemap_source": record.sitemap_source,
                    "sitemap_sources": ";".join(record.sitemap_sources),
                    "occurrence_count": record.occurrence_count,
                    "eligible": str(record.eligible).lower(),
                    "exclusion_reasons": ";".join(record.exclusion_reasons),
                    "robots_allowed": str(record.robots_allowed).lower(),
                    "robots_matched_rule": record.robots_matched_rule or "",
                }
            )

    with summary_json_path.open("w", encoding="utf-8") as handle:
        json.dump(report.summary, handle, indent=2, ensure_ascii=False)

    if missing_sitemaps_path is not None:
        missing_sitemaps_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [item["url"] for item in report.missing_sitemaps]
        content = "\n".join(lines) + ("\n" if lines else "")
        missing_sitemaps_path.write_text(content, encoding="utf-8")


_DIRECT_SENSITIVE_ROUTES = {
    "/reset-password": "password_reset_route_never_accessed",
    "/forgot-password": "password_reset_route_never_accessed",
    "/change-password": "password_reset_route_never_accessed",
    "/login": "login_route_never_accessed",
    "/signin": "login_route_never_accessed",
    "/sign-in": "login_route_never_accessed",
    "/logout": "session_logout_route_never_accessed",
    "/signout": "session_logout_route_never_accessed",
    "/netbanking": "netbanking_portal_route_never_accessed",
    "/netbanking/logout": "session_logout_route_never_accessed",
}

_ACTION_SLUG_HINTS = (
    "unblock",
    "-update",
    "-modification",
    "rekyc",
    "reset-password",
    "logout",
)


@dataclass(frozen=True)
class ExclusionReviewRow:
    """Audit row for reviewing a single excluded URL before crawling."""

    url: str
    original_exclusion_reason: str
    robots_allowed: bool
    public_page_check: str
    final_decision: str
    decision_reason: str


def _classify_support_slug_hint(path: str) -> str:
    """Distinguish informational help slugs from potentially action-oriented slugs."""
    lowered = path.lower().rstrip("/")
    if any(hint in lowered for hint in _ACTION_SLUG_HINTS):
        return "possible_action_or_service_form_slug"
    return "informational_help_slug"


def _looks_like_login_gate(final_url: str, html_text: str) -> bool:
    """Return True if an HTTP 200 HTML response looks like a login or auth wall."""
    final_path = urlsplit(final_url).path.lower()
    if any(seg in {"login", "signin", "sign-in", "oauth", "auth"} for seg in final_path.split("/") if seg):
        return True
    lowered = html_text[:8000].lower()
    return 'type="password"' in lowered or "type='password'" in lowered


def _normalize_allowed_inventory_hosts(allowed_hosts: set[str] | None) -> set[str]:
    """Require and normalize the explicit host policy used by inventory review."""
    if not allowed_hosts:
        raise ValueError("allowed_hosts must be explicitly configured")
    normalized: set[str] = set()
    for host in allowed_hosts:
        candidate = host.strip().rstrip(".")
        if not candidate:
            continue
        try:
            normalized.add(candidate.encode("idna").decode("ascii").lower())
        except UnicodeError:
            continue
    if not normalized:
        raise ValueError("allowed_hosts must contain a valid hostname")
    return normalized


def _validate_inventory_review_url(
    url: str,
    *,
    allowed_hosts: set[str],
) -> tuple[bool, str]:
    """Validate an inventory URL or redirect before issuing its HTTP request."""
    try:
        if any(ord(character) <= 0x20 or ord(character) == 0x7F for character in url) or "\\" in url:
            return False, "invalid_url"
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
        if (
            parts.scheme.lower() != "https"
            or not parts.netloc
            or not hostname
            or parts.username is not None
            or parts.password is not None
            or parts.fragment
            or port not in (None, 443)
        ):
            return False, "invalid_url"
        normalized_host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if normalized_host not in allowed_hosts:
            return False, "out_of_scope_domain"
        try:
            address = ipaddress.ip_address(normalized_host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            return False, "non_public_ip_address"
        return True, "permitted"
    except (UnicodeError, ValueError):
        return False, "invalid_url"


def review_excluded_inventory_urls(
    inventory_csv_path: Path,
    *,
    user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)",
    timeout: float = 20.0,
    request_delay_seconds: float = 0.5,
    max_response_bytes: int | None = None,
    max_redirects: int = 5,
    allowed_hosts: set[str] | None = None,
    client: httpx.Client | None = None,
) -> list[ExclusionReviewRow]:
    """Review excluded URLs from sitemap_inventory.csv without bypassing Cloudflare or hitting sensitive pages."""
    max_response_bytes = configured_response_limit(max_response_bytes)
    effective_hosts = _normalize_allowed_inventory_hosts(allowed_hosts)
    with inventory_csv_path.open("r", encoding="utf-8", newline="") as handle:
        excluded_rows = [
            row for row in csv.DictReader(handle) if row.get("eligible", "").lower() == "false"
        ]

    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    }
    effective_allowed_hosts = {
        host.lower() for host in (allowed_hosts or {"www.au.bank.in", "au.bank.in"})
    }
    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers=headers,
    )

    reviews: list[ExclusionReviewRow] = []
    checked_live_count = 0

    try:
        for row in excluded_rows:
            url = row["normalized_url"]
            original_reason = row.get("exclusion_reasons", "")
            robots_allowed = row.get("robots_allowed", "true").lower() == "true"
            initial_ok, initial_reason = _validate_inventory_review_url(
                url,
                allowed_hosts=effective_hosts,
            )
            try:
                path_lower = urlsplit(url).path.lower().rstrip("/") or "/"
            except ValueError:
                path_lower = ""

            if not initial_ok:
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check=initial_reason,
                        final_decision="exclude",
                        decision_reason=initial_reason,
                    )
                )
                continue

            if not robots_allowed or "robots_disallowed" in original_reason:
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check="skipped_robots_disallowed",
                        final_decision="exclude",
                        decision_reason="robots_disallowed",
                    )
                )
                continue

            if path_lower in _DIRECT_SENSITIVE_ROUTES:
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check="skipped_sensitive_route",
                        final_decision="exclude",
                        decision_reason=_DIRECT_SENSITIVE_ROUTES[path_lower],
                    )
                )
                continue

            initial_ok, initial_reason = validate_request_url(
                url, allowed_hosts=effective_allowed_hosts
            )
            if not initial_ok:
                reviews.append(ExclusionReviewRow(
                    url=url, original_exclusion_reason=original_reason,
                    robots_allowed=robots_allowed, public_page_check="skipped_unsafe_url",
                    final_decision="exclude", decision_reason=initial_reason,
                ))
                continue

            if not path_lower.startswith("/support/contact-us/"):
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check="skipped_non_support_excluded_route",
                        final_decision="exclude",
                        decision_reason=original_reason or "excluded_by_scope",
                    )
                )
                continue

            if checked_live_count > 0 and request_delay_seconds > 0:
                time.sleep(request_delay_seconds)
            checked_live_count += 1

            slug_hint = _classify_support_slug_hint(path_lower)
            resp: httpx.Response | None = None
            try:
                robots_url = urljoin(f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/", "robots.txt")
                robots_doc = fetch_robots_txt(
                    robots_url, user_agent=user_agent, timeout=timeout,
                    client=active_client, allowed_hosts=effective_allowed_hosts,
                    max_response_bytes=max_response_bytes,
                )
                if not evaluate_url_against_robots(url, robots_doc, user_agent).allowed:
                    reviews.append(ExclusionReviewRow(
                        url=url, original_exclusion_reason=original_reason,
                        robots_allowed=False, public_page_check="skipped_robots_disallowed",
                        final_decision="exclude", decision_reason="robots_disallowed_or_unavailable",
                    ))
                    continue
                current_url = url
                redirect_hops = 0
                while True:
                    request = active_client.build_request("GET", current_url, headers=headers)
                    resp = active_client.send(request, stream=True, follow_redirects=False)
                    if not (resp.is_redirect and "location" in resp.headers):
                        break
                    redirect_hops += 1
                    if redirect_hops > max_redirects:
                        resp.close()
                        raise ValueError("too_many_review_redirects")
                    try:
                        raw_next_url = urljoin(current_url, resp.headers["location"])
                        next_ok, next_reason = validate_request_url(
                            raw_next_url,
                            allowed_hosts=effective_allowed_hosts,
                        )
                        next_url = normalize_url(raw_next_url)
                        if next_ok:
                            next_ok, next_reason = _validate_inventory_review_url(
                                next_url,
                                allowed_hosts=effective_hosts,
                            )
                        if next_ok:
                            next_path = urlsplit(next_url).path.lower().rstrip("/") or "/"
                            if next_path in _DIRECT_SENSITIVE_ROUTES:
                                next_ok, next_reason = False, _DIRECT_SENSITIVE_ROUTES[next_path]
                            elif classify_url(next_url)[0] == "asset":
                                next_ok, next_reason = False, "non_document_asset"
                            elif not evaluate_url_against_robots(
                                next_url, robots_doc, user_agent
                            ).allowed:
                                next_ok, next_reason = False, "robots_disallowed_or_unavailable"
                            elif (
                                has_private_or_auth_path(next_url)
                                and not next_path.startswith("/support/contact-us/")
                            ):
                                next_ok, next_reason = False, "authenticated_or_private_scope"
                        if not next_ok:
                            raise ValueError(f"review_redirect_blocked:{next_reason}")
                    finally:
                        resp.close()
                    current_url = next_url
                cf_mitigated = resp.headers.get("cf-mitigated", "").lower()
                if resp.status_code == 403 and cf_mitigated == "challenge":
                    resp.close()
                    reviews.append(
                        ExclusionReviewRow(
                            url=url,
                            original_exclusion_reason=original_reason,
                            robots_allowed=robots_allowed,
                            public_page_check="http_403_cf_mitigated_challenge",
                            final_decision="exclude",
                            decision_reason=f"uncertain_cloudflare_403_{slug_hint}",
                        )
                    )
                elif 200 <= resp.status_code < 300:
                    final_url = current_url
                    response_text = read_response_bounded(
                        resp,
                        max_response_bytes=max_response_bytes,
                    ).decode(resp.encoding or "utf-8", errors="replace")
                    if _looks_like_login_gate(final_url, response_text):
                        reviews.append(
                            ExclusionReviewRow(
                                url=url,
                                original_exclusion_reason=original_reason,
                                robots_allowed=robots_allowed,
                                public_page_check=f"http_{resp.status_code}_login_gate",
                                final_decision="exclude",
                                decision_reason="authenticated_login_gate_detected",
                            )
                        )
                    else:
                        reviews.append(
                            ExclusionReviewRow(
                                url=url,
                                original_exclusion_reason=original_reason,
                                robots_allowed=robots_allowed,
                                public_page_check=f"http_{resp.status_code}_public_html",
                                final_decision="include",
                                decision_reason=f"verified_public_support_page_{slug_hint}",
                            )
                        )
                else:
                    resp.close()
                    reviews.append(
                        ExclusionReviewRow(
                            url=url,
                            original_exclusion_reason=original_reason,
                            robots_allowed=robots_allowed,
                            public_page_check=f"http_{resp.status_code}",
                            final_decision="exclude",
                            decision_reason=f"uncertain_http_{resp.status_code}_{slug_hint}",
                        )
                    )
            except ResponseTooLargeError:
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check="response_too_large",
                        final_decision="exclude",
                        decision_reason="response_too_large",
                    )
                )
            except ValueError as exc:
                blocked = str(exc).startswith("review_redirect_blocked")
                reviews.append(ExclusionReviewRow(
                    url=url, original_exclusion_reason=original_reason,
                    robots_allowed=robots_allowed,
                    public_page_check="error_unsafe_redirect" if blocked else "error_ValueError",
                    final_decision="exclude",
                    decision_reason="unsafe_redirect_blocked" if blocked else "uncertain_fetch_error",
                ))
            except httpx.HTTPError as exc:
                reviews.append(
                    ExclusionReviewRow(
                        url=url,
                        original_exclusion_reason=original_reason,
                        robots_allowed=robots_allowed,
                        public_page_check=safe_transport_reason(exc),
                        final_decision="exclude",
                        decision_reason=f"uncertain_fetch_error_{slug_hint}",
                    )
                )
            finally:
                if resp is not None:
                    resp.close()
    finally:
        if owns_client:
            active_client.close()

    return reviews


def write_exclusion_review_and_update_inventory(
    reviews: list[ExclusionReviewRow],
    *,
    review_csv_path: Path,
    inventory_csv_path: Path,
    summary_json_path: Path,
) -> dict[str, Any]:
    """Write exclusion_review.csv and apply confirmed include decisions to inventory and summary."""
    review_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with review_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "url",
                "original_exclusion_reason",
                "robots_allowed",
                "public_page_check",
                "final_decision",
                "decision_reason",
            ],
        )
        writer.writeheader()
        for item in reviews:
            writer.writerow(
                {
                    "url": item.url,
                    "original_exclusion_reason": item.original_exclusion_reason,
                    "robots_allowed": str(item.robots_allowed).lower(),
                    "public_page_check": item.public_page_check,
                    "final_decision": item.final_decision,
                    "decision_reason": item.decision_reason,
                }
            )

    decisions_by_url = {item.url: item for item in reviews}
    changed_to_include: list[str] = []

    with inventory_csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    for row in rows:
        review = decisions_by_url.get(row["normalized_url"])
        if review is None:
            continue
        if review.final_decision == "include" and row.get("robots_allowed", "false").lower() == "true":
            if row.get("eligible", "").lower() != "true":
                changed_to_include.append(row["normalized_url"])
            row["eligible"] = "true"
            row["exclusion_reasons"] = ""

    if changed_to_include:
        with inventory_csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    eligible_rows = [r for r in rows if r.get("eligible", "").lower() == "true"]
    excluded_rows = [r for r in rows if r.get("eligible", "").lower() != "true"]
    eligible_cat = Counter(r.get("category", "html") for r in eligible_rows)
    exclusion_counts = Counter()
    for r in excluded_rows:
        for reason in (r.get("exclusion_reasons") or "").split(";"):
            if reason:
                exclusion_counts[reason] += 1

    if summary_json_path.is_file():
        summary = json.loads(summary_json_path.read_text(encoding="utf-8"))
        summary["urls"]["unique_eligible_urls_count"] = len(eligible_rows)
        summary["urls"]["unique_excluded_urls_count"] = len(excluded_rows)
        summary["urls"]["eligible_category_counts"] = {
            "html_non_blog": eligible_cat.get("html", 0),
            "blog": eligible_cat.get("blog", 0),
            "html_total": eligible_cat.get("html", 0) + eligible_cat.get("blog", 0),
            "pdf": eligible_cat.get("pdf", 0),
            "asset": eligible_cat.get("asset", 0),
        }
        summary["urls"]["exclusion_reason_counts"] = dict(sorted(exclusion_counts.items()))
        summary["exclusion_review"] = {
            "reviewed_count": len(reviews),
            "promoted_to_eligible_count": len(changed_to_include),
            "promoted_urls": changed_to_include,
            "kept_excluded_count": sum(1 for r in reviews if r.final_decision == "exclude"),
            "review_csv": str(review_csv_path),
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        }
        summary_json_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    return {
        "reviewed_count": len(reviews),
        "promoted_to_eligible_count": len(changed_to_include),
        "promoted_urls": changed_to_include,
        "final_eligible_count": len(eligible_rows),
        "final_excluded_count": len(excluded_rows),
    }
