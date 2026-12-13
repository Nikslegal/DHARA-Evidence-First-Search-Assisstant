"""Evidence-preserving chunk construction for extracted HTML, blog, and PDF documents."""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from app.schemas.crawl import ChunkData

if TYPE_CHECKING:
    from app.models.crawl import CrawledDocument


_TOKEN_RE = re.compile(r"\w+|[^\w\s]", flags=re.UNICODE)
_NUMBER_RE = re.compile(r"(?<!\w)[+-]?\d[\d,]*(?:\.\d+)?%?(?!\w)")


@dataclass(frozen=True)
class _Section:
    text: str
    heading: str | None = None
    page_number: int | None = None


def _token_spans(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in _TOKEN_RE.finditer(text)]


def _parse_headings(headings_json: str) -> list[tuple[str, str]]:
    raw_headings = json.loads(headings_json)
    if not isinstance(raw_headings, list):
        raise ValueError("Document headings_json must contain a JSON list")

    headings: list[tuple[str, str]] = []
    for heading in raw_headings:
        if not isinstance(heading, dict):
            raise ValueError("Each document heading must be a JSON object")
        level = heading.get("level")
        text = heading.get("text")
        if not isinstance(level, str) or not isinstance(text, str) or not text.strip():
            raise ValueError("Each document heading must contain non-empty text and a level")
        headings.append((level, " ".join(text.split())))
    return headings


def _html_sections(document: CrawledDocument) -> list[_Section]:
    headings = _parse_headings(document.headings_json)
    heading_index = 0
    current_heading: str | None = None
    current_lines: list[str] = []
    sections: list[_Section] = []

    def flush() -> None:
        section_text = "\n".join(current_lines).strip()
        if section_text:
            sections.append(_Section(text=section_text, heading=current_heading))

    for line in document.extracted_text.splitlines():
        normalized_line = " ".join(line.strip().lstrip("#").split())
        matching_index: int | None = None
        for index in range(heading_index, len(headings)):
            if normalized_line.casefold() == headings[index][1].casefold():
                matching_index = index
                break

        if matching_index is not None:
            flush()
            heading_index = matching_index + 1
            current_heading = headings[matching_index][1]
            current_lines = [line]
        else:
            current_lines.append(line)

    flush()
    return sections


def _pdf_sections(document: CrawledDocument) -> list[_Section]:
    pages = sorted(document.pages, key=lambda page: page.page_number)
    if pages:
        return [
            _Section(text=page.text.strip(), page_number=page.page_number)
            for page in pages
            if page.text.strip()
        ]

    sections: list[_Section] = []
    page_number: int | None = None
    page_lines: list[str] = []

    def flush() -> None:
        page_text = "\n".join(page_lines).strip()
        if page_text:
            sections.append(_Section(text=page_text, page_number=page_number))

    for line in document.extracted_text.splitlines():
        marker = re.fullmatch(r"\s*\[Page\s+([1-9]\d*)\]\s*", line)
        if marker:
            flush()
            page_number = int(marker.group(1))
            page_lines = []
        else:
            page_lines.append(line)
    flush()
    return sections


def _is_table_line(line: str) -> bool:
    return (
        "|" in line
        or "\t" in line
        or (bool(_NUMBER_RE.search(line)) and re.search(r"\s{2,}", line) is not None)
    )


def _table_ranges(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    lines: list[tuple[str, int, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        lines.append((content, offset, offset + len(content)))
        offset += len(line)

    marked = [_is_table_line(line) for line, _, _ in lines]
    numeric_lines = [
        index
        for index, (line, _, _) in enumerate(lines)
        if _NUMBER_RE.search(line) and re.search(r"[^\W\d_]", line, flags=re.UNICODE)
    ]
    for left, right in zip(numeric_lines, numeric_lines[1:]):
        if right == left + 1 and not marked[left] and not marked[right]:
            marked[left] = True
            marked[right] = True

    ranges = [
        (start, end)
        for is_table, (_, start, end) in zip(marked, lines)
        if is_table and end > start
    ]
    if not ranges:
        return []

    token_starts = [start for start, _ in spans]
    token_ranges: list[tuple[int, int]] = []
    for start, end in ranges:
        first = bisect_left(token_starts, start)
        last = bisect_left(token_starts, end)
        if first < last:
            token_ranges.append((first, last))
    return token_ranges


def _window_text(text: str, spans: list[tuple[int, int]], start: int, end: int) -> str:
    return text[spans[start][0] : spans[end - 1][1]].strip()


def _chunk_section(
    section: _Section,
    *,
    target_tokens: int,
    max_tokens: int,
    overlap_tokens: int,
) -> list[tuple[str, int, str | None, int | None]]:
    spans = _token_spans(section.text)
    if not spans:
        return []

    chunk_limit = min(target_tokens, max_tokens)
    overlap = min(overlap_tokens, chunk_limit - 1)
    stride = max(1, chunk_limit - overlap)
    table_ranges = [
        (first, last)
        for first, last in _table_ranges(section.text, spans)
        if last - first <= max_tokens
    ]
    chunks: list[tuple[str, int, str | None, int | None]] = []
    start = 0

    while start < len(spans):
        for first, last in table_ranges:
            if first <= start < last:
                start = first
                break

        end = min(start + chunk_limit, len(spans))
        if end < len(spans):
            for first, last in table_ranges:
                if first < end <= last:
                    if first > start:
                        end = first
                    elif last - first <= max_tokens:
                        end = last
                    break

        if end <= start:
            end = min(start + 1, len(spans))

        chunk_text = _window_text(section.text, spans, start, end)
        if chunk_text:
            chunks.append(
                (
                    chunk_text,
                    len(_TOKEN_RE.findall(chunk_text)),
                    section.heading,
                    section.page_number,
                )
            )
        if end == len(spans):
            break
        next_start = max(start + 1, end - overlap if overlap else end)
        for first, last in table_ranges:
            if first < next_start < last and end >= last:
                next_start = last
                break
        start = next_start

    return chunks


def chunk_document(
    document: CrawledDocument,
    *,
    target_tokens: int = 500,
    max_tokens: int = 600,
    overlap_tokens: int = 75,
) -> list[ChunkData]:
    """Build ordered chunks while retaining the source and section provenance."""
    if target_tokens < 1:
        raise ValueError("target_tokens must be at least 1")
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    if overlap_tokens < 0:
        raise ValueError("overlap_tokens cannot be negative")

    sections = (
        _pdf_sections(document)
        if document.category.lower() == "pdf" or document.pages
        else _html_sections(document)
    )

    chunks: list[ChunkData] = []
    for section in sections:
        for text, token_count, heading, page_number in _chunk_section(
            section,
            target_tokens=target_tokens,
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
        ):
            digest_input = "\0".join(
                (
                    text,
                    heading or "",
                    str(page_number or ""),
                )
            )
            chunks.append(
                ChunkData(
                    document_id=document.id,
                    chunk_index=len(chunks),
                    chunk_hash=hashlib.sha256(digest_input.encode("utf-8")).hexdigest(),
                    text=text,
                    token_count=token_count,
                    char_count=len(text),
                    source_url=document.source_url,
                    canonical_url=document.canonical_url,
                    title=document.title,
                    category=document.category,
                    section_heading=heading,
                    page_number=page_number,
                    content_sha256=document.content_sha256,
                    fetched_at=document.fetched_at,
                )
            )
    return chunks
