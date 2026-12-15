"""Low-level URL safety checks shared by crawler request paths."""

from __future__ import annotations

from urllib.parse import urlsplit

_PRIVATE_OR_AUTH_SEGMENTS = {
    "login", "signin", "sign-in", "logout", "signout", "sign-out",
    "netbanking", "internet-banking", "ibanking", "myaccount", "my-account",
    "customer-portal", "user-profile", "profile", "oauth", "oauth2", "sso",
    "auth", "forgot-password", "reset-password", "change-password", "otp",
    "mpin", "admin", "wp-admin", "cgi-bin",
}


def validate_request_url(url: str, *, allowed_hosts: set[str]) -> tuple[bool, str]:
    """Reject unsafe schemes, authority components, and non-approved exact hosts."""
    try:
        parts = urlsplit(url)
        hostname = (parts.hostname or "").encode("idna").decode("ascii").lower()
        _ = parts.port
    except (ValueError, UnicodeError):
        return False, "invalid_url"
    if parts.scheme.lower() not in {"http", "https"}:
        return False, "invalid_scheme"
    if not hostname or parts.username is not None or parts.password is not None:
        return False, "invalid_authority"
    if hostname not in {host.encode("idna").decode("ascii").lower() for host in allowed_hosts}:
        return False, "out_of_scope_domain"
    return True, "permitted"


def has_private_or_auth_path(url: str) -> bool:
    """Return whether a path contains a route segment excluded by crawler scope."""
    try:
        path = urlsplit(url).path
    except ValueError:
        return True
    return any(
        segment.lower() in _PRIVATE_OR_AUTH_SEGMENTS
        for segment in path.split("/")
        if segment
    )
