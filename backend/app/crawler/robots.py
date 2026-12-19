"""robots.txt fetching, parsing, and RFC 9309 rule evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import re
from urllib.parse import urljoin, urlparse, urlsplit

import httpx

from app.crawler.transport import (
    ResponseTooLargeError,
    configured_response_limit,
    read_response_bounded,
    safe_transport_reason,
)
from app.crawler.url_policy import has_private_or_auth_path, validate_request_url


@dataclass(frozen=True)
class RobotsRule:
    """A single Allow or Disallow directive inside a User-agent group."""

    directive: str
    pattern: str


@dataclass
class RobotsGroup:
    """A grouped set of User-agent tokens and their associated directives."""

    user_agents: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)
    disallow: list[str] = field(default_factory=list)
    crawl_delay: float | None = None
    rules: list[RobotsRule] = field(default_factory=list)


@dataclass(frozen=True)
class RobotsEvaluation:
    """Result of evaluating a URL against a parsed robots.txt document."""

    allowed: bool
    matched_group: str | None
    matched_rule: str | None
    reason: str


@dataclass
class RobotsDocument:
    """Parsed representation of a fetched robots.txt file."""

    source_url: str
    final_url: str
    status_code: int | None
    content_type: str | None
    raw_text: str
    groups: list[RobotsGroup] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def is_accessible(self) -> bool:
        """Return True when robots.txt returned a 2xx HTTP status without transport error."""
        return self.error is None and self.status_code is not None and 200 <= self.status_code < 300


def _strip_comment(line: str) -> str:
    """Remove any '#' comment suffix and trim surrounding whitespace."""
    if "#" in line:
        line = line.split("#", 1)[0]
    return line.strip()


def parse_robots_txt(
    content: str,
    *,
    source_url: str = "",
    final_url: str = "",
    status_code: int | None = 200,
    content_type: str | None = "text/plain",
    error: str | None = None,
) -> RobotsDocument:
    """Parse robots.txt text into User-agent groups and Sitemap directives."""
    groups: list[RobotsGroup] = []
    sitemaps: list[str] = []
    seen_sitemaps: set[str] = set()

    current_group: RobotsGroup | None = None
    seen_non_ua_directive = False

    for raw_line in content.splitlines():
        line = _strip_comment(raw_line)
        if not line or ":" not in line:
            continue

        field_name, raw_value = line.split(":", 1)
        directive = field_name.strip().lower()
        value = raw_value.strip()

        if directive == "sitemap":
            if value and value not in seen_sitemaps:
                seen_sitemaps.add(value)
                sitemaps.append(value)
            continue

        if directive == "user-agent":
            if not value:
                continue
            if current_group is None or seen_non_ua_directive:
                current_group = RobotsGroup()
                groups.append(current_group)
                seen_non_ua_directive = False
            if value not in current_group.user_agents:
                current_group.user_agents.append(value)
            continue

        if current_group is None:
            continue

        if directive == "allow":
            seen_non_ua_directive = True
            if value:
                current_group.allow.append(value)
                current_group.rules.append(RobotsRule(directive="allow", pattern=value))
        elif directive == "disallow":
            seen_non_ua_directive = True
            current_group.disallow.append(value)
            if value:
                current_group.rules.append(RobotsRule(directive="disallow", pattern=value))
        elif directive == "crawl-delay":
            seen_non_ua_directive = True
            try:
                current_group.crawl_delay = float(value)
            except ValueError:
                pass

    return RobotsDocument(
        source_url=source_url,
        final_url=final_url or source_url,
        status_code=status_code,
        content_type=content_type,
        raw_text=content,
        groups=groups,
        sitemaps=sitemaps,
        error=error,
    )


def _extract_product_token(user_agent: str) -> str:
    """Extract the leading product token from a User-Agent header value."""
    token = user_agent.strip().split("/", 1)[0].split(" ", 1)[0]
    return token.lower()


def select_matching_groups(doc: RobotsDocument, user_agent: str) -> tuple[str | None, list[RobotsGroup]]:
    """Select the highest-priority User-agent group(s) matching the given User-Agent."""
    agent_token = _extract_product_token(user_agent)
    best_specific_len = -1
    specific_groups: list[RobotsGroup] = []
    matched_label: str | None = None
    wildcard_groups: list[RobotsGroup] = []

    for group in doc.groups:
        for ua in group.user_agents:
            ua_lower = ua.strip().lower()
            if ua_lower == "*":
                wildcard_groups.append(group)
                continue
            if agent_token and (agent_token.startswith(ua_lower) or ua_lower in agent_token):
                if len(ua_lower) > best_specific_len:
                    best_specific_len = len(ua_lower)
                    specific_groups = [group]
                    matched_label = ua
                elif len(ua_lower) == best_specific_len and group not in specific_groups:
                    specific_groups.append(group)

    if specific_groups:
        return matched_label, specific_groups
    if wildcard_groups:
        return "*", wildcard_groups
    return None, []


def _compile_robots_pattern(pattern: str) -> re.Pattern[str]:
    """Compile an RFC 9309 path pattern supporting '*' and trailing '$'."""
    end_anchor = pattern.endswith("$")
    core = pattern[:-1] if end_anchor else pattern
    parts = [re.escape(part) for part in core.split("*")]
    regex = "^" + ".*".join(parts)
    if end_anchor:
        regex += "$"
    return re.compile(regex)


def _rule_matches_path(pattern: str, target_path: str) -> bool:
    """Return True if a robots Allow/Disallow pattern matches the request path+query."""
    if not pattern:
        return False
    return _compile_robots_pattern(pattern).match(target_path) is not None


def _extract_target_path(url: str) -> str:
    """Return path + query string as matched by robots.txt rules."""
    parsed = urlparse(url)
    path = parsed.path or "/"
    if parsed.query:
        return f"{path}?{parsed.query}"
    return path


def evaluate_url_against_robots(
    url: str,
    doc: RobotsDocument,
    user_agent: str,
) -> RobotsEvaluation:
    """Evaluate whether a URL is allowed under the applicable robots.txt rules."""
    if doc.error is not None or doc.status_code is None:
        return RobotsEvaluation(
            allowed=False,
            matched_group=None,
            matched_rule=None,
            reason="robots_fetch_error",
        )

    if doc.status_code in (404, 410):
        return RobotsEvaluation(
            allowed=True,
            matched_group=None,
            matched_rule=None,
            reason="robots_not_found_open",
        )

    if not doc.is_accessible:
        return RobotsEvaluation(
            allowed=False,
            matched_group=None,
            matched_rule=None,
            reason=f"robots_http_status_{doc.status_code}",
        )

    matched_group_label, groups = select_matching_groups(doc, user_agent)
    if not groups:
        return RobotsEvaluation(
            allowed=True,
            matched_group=None,
            matched_rule=None,
            reason="no_matching_robots_group",
        )

    target_path = _extract_target_path(url)
    best_rule: RobotsRule | None = None
    best_len = -1

    for group in groups:
        for rule in group.rules:
            if not _rule_matches_path(rule.pattern, target_path):
                continue
            rule_len = len(rule.pattern)
            if rule_len > best_len:
                best_len = rule_len
                best_rule = rule
            elif rule_len == best_len and best_rule is not None:
                # RFC 9309: when Allow and Disallow have equal match length, Allow wins.
                if rule.directive == "allow" and best_rule.directive == "disallow":
                    best_rule = rule

    if best_rule is None:
        return RobotsEvaluation(
            allowed=True,
            matched_group=matched_group_label,
            matched_rule=None,
            reason="allowed",
        )

    rule_repr = f"{best_rule.directive.capitalize()}: {best_rule.pattern}"
    if best_rule.directive == "disallow":
        return RobotsEvaluation(
            allowed=False,
            matched_group=matched_group_label,
            matched_rule=rule_repr,
            reason="robots_disallowed",
        )

    return RobotsEvaluation(
        allowed=True,
        matched_group=matched_group_label,
        matched_rule=rule_repr,
        reason="allowed_explicit",
    )


def fetch_robots_txt(
    robots_url: str,
    *,
    user_agent: str,
    timeout: float = 20.0,
    client: httpx.Client | None = None,
    allowed_hosts: set[str] | None = None,
    max_redirects: int = 5,
    max_response_bytes: int | None = None,
) -> RobotsDocument:
    """Fetch and parse a robots.txt resource using httpx."""
    max_response_bytes = configured_response_limit(max_response_bytes)
    try:
        initial_host = (urlsplit(robots_url).hostname or "").lower()
    except ValueError:
        initial_host = ""
    hosts = {host.lower() for host in (allowed_hosts or ({initial_host} if initial_host else set()))}
    valid, reason = validate_request_url(robots_url, allowed_hosts=hosts)
    if valid and has_private_or_auth_path(robots_url):
        valid, reason = False, "authenticated_or_private_scope"
    if valid:
        try:
            hostname = (urlsplit(robots_url).hostname or "").rstrip(".").lower()
            address = ipaddress.ip_address(hostname)
            if not address.is_global:
                valid, reason = False, "non_public_ip_address"
        except ValueError:
            if hostname == "localhost" or hostname.endswith((".localhost", ".local")):
                valid, reason = False, "non_public_host"
    if not valid:
        return RobotsDocument(
            source_url=robots_url,
            final_url=robots_url,
            status_code=None,
            content_type=None,
            raw_text="",
            error=f"robots_url_{reason}",
        )

    headers = {
        "User-Agent": user_agent,
        "Accept": "text/plain,text/*;q=0.9,*/*;q=0.1",
    }
    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers=headers,
    )
    response: httpx.Response | None = None
    try:
        current_url = robots_url
        redirect_hops = 0
        while True:
            request = active_client.build_request("GET", current_url, headers=headers)
            response = active_client.send(request, stream=True, follow_redirects=False)
            if response.is_redirect and "location" in response.headers:
                redirect_hops += 1
                status_code = response.status_code
                content_type = response.headers.get("content-type")
                if redirect_hops > max_redirects:
                    response.close()
                    return RobotsDocument(
                        source_url=robots_url,
                        final_url=current_url,
                        status_code=status_code,
                        content_type=content_type,
                        raw_text="",
                        error="too_many_redirects",
                    )
                next_url = urljoin(current_url, response.headers["location"])
                valid, reason = validate_request_url(next_url, allowed_hosts=hosts)
                if valid and has_private_or_auth_path(next_url):
                    valid, reason = False, "authenticated_or_private_scope"
                if valid:
                    parts = urlsplit(next_url)
                    next_host = (parts.hostname or "").rstrip(".").lower()
                    if parts.scheme.lower() != "https":
                        valid, reason = False, "invalid_scheme"
                    else:
                        try:
                            address = ipaddress.ip_address(next_host)
                            if not address.is_global:
                                valid, reason = False, "non_public_ip_address"
                        except ValueError:
                            if next_host == "localhost" or next_host.endswith((".localhost", ".local")):
                                valid, reason = False, "non_public_host"
                if not valid:
                    response.close()
                    return RobotsDocument(
                        source_url=robots_url,
                        final_url=next_url,
                        status_code=status_code,
                        content_type=content_type,
                        raw_text="",
                        error="redirect_blocked",
                    )
                response.close()
                current_url = next_url
                continue
            break
        content_type = response.headers.get("content-type")
        if 200 <= response.status_code < 300:
            raw_body = read_response_bounded(
                response,
                max_response_bytes=max_response_bytes,
            )
            return parse_robots_txt(
                raw_body.decode(response.encoding or "utf-8", errors="replace"),
                source_url=robots_url,
                final_url=current_url,
                status_code=response.status_code,
                content_type=content_type,
            )
        response.close()
        return RobotsDocument(
            source_url=robots_url,
            final_url=current_url,
            status_code=response.status_code,
            content_type=content_type,
            raw_text="",
            error=None if response.status_code in (404, 410) else f"HTTP {response.status_code}",
        )
    except ResponseTooLargeError:
        return RobotsDocument(
            source_url=robots_url,
            final_url=robots_url,
            status_code=None,
            content_type=None,
            raw_text="",
            error="response_too_large",
        )
    except httpx.HTTPError as exc:
        return RobotsDocument(
            source_url=robots_url,
            final_url=robots_url,
            status_code=None,
            content_type=None,
            raw_text="",
            error=safe_transport_reason(exc),
        )
    except (UnicodeError, ValueError):
        return RobotsDocument(
            source_url=robots_url,
            final_url=robots_url,
            status_code=None,
            content_type=None,
            raw_text="",
            error="invalid_redirect_url",
        )
    finally:
        if response is not None:
            response.close()
        if owns_client:
            active_client.close()
