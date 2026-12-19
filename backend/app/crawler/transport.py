"""Bounded HTTP response reading and safe crawler transport categories."""

from __future__ import annotations

import httpx


DEFAULT_MAX_RESPONSE_BYTES = 25 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024


class ResponseTooLargeError(ValueError):
    """Raised when a response exceeds the configured decoded-body limit."""


def configured_response_limit(value: int | None) -> int:
    """Resolve an explicit limit or the application crawler setting."""
    if value is None:
        from app.core.config import get_settings

        value = get_settings().crawler_max_response_bytes
    if isinstance(value, bool) or value < 1:
        raise ValueError("crawler response limit must be positive")
    return value


def read_response_bounded(
    response: httpx.Response,
    *,
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
) -> bytes:
    """Read a streamed response under a hard decoded-byte cap and always close it."""
    if isinstance(max_response_bytes, bool) or max_response_bytes < 1:
        response.close()
        raise ValueError("max_response_bytes must be positive")

    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length.strip())
        except (AttributeError, ValueError):
            declared_size = -1
        if declared_size >= 0 and declared_size > max_response_bytes:
            response.close()
            raise ResponseTooLargeError("response_too_large")

    body = bytearray()
    try:
        for chunk in response.iter_bytes(chunk_size=_READ_CHUNK_BYTES):
            if len(body) + len(chunk) > max_response_bytes:
                raise ResponseTooLargeError("response_too_large")
            body.extend(chunk)
        return bytes(body)
    finally:
        response.close()


def safe_transport_reason(error: httpx.HTTPError) -> str:
    """Map transport exceptions to bounded categories without exception text."""
    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, httpx.InvalidURL):
        return "invalid_url"
    if isinstance(error, httpx.RemoteProtocolError):
        return "invalid_response"
    if isinstance(error, (httpx.ConnectError, httpx.NetworkError)):
        return "connection_failed"
    if isinstance(error, httpx.DecodingError):
        return "invalid_response"
    return "transport_error"
