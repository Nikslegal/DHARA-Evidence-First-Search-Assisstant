"""Public PDF content extraction using PyMuPDF while preserving page numbers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf

from app.schemas.crawl import ExtractedContent, ExtractedPage


def extract_pdf_content(
    pdf_bytes: bytes,
    *,
    source_url: str,
    final_url: str,
    content_type: str,
    content_sha256: str,
    fetched_at: datetime,
) -> ExtractedContent:
    """Extract text page-by-page from a PDF document using PyMuPDF."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        metadata = doc.metadata or {}
        raw_title = (metadata.get("title") or "").strip()
        if not raw_title:
            filename = Path(urlsplit(final_url).path).name
            raw_title = filename or None

        pages: list[ExtractedPage] = []
        non_empty_sections: list[str] = []

        for idx in range(len(doc)):
            page_number = idx + 1
            page_text = (doc[idx].get_text("text") or "").strip()
            pages.append(ExtractedPage(page_number=page_number, text=page_text))
            if page_text:
                non_empty_sections.append(f"[Page {page_number}]\n{page_text}")

        extracted_text = "\n\n".join(non_empty_sections)
        word_count = len(extracted_text.split()) if extracted_text else 0

        return ExtractedContent(
            source_url=source_url,
            final_url=final_url,
            canonical_url=final_url,
            category="pdf",
            content_type=content_type,
            title=raw_title,
            headings=[],
            published_at=None,
            extracted_text=extracted_text,
            extractor_used="pymupdf",
            word_count=word_count,
            page_count=len(doc),
            pages=pages,
            content_sha256=content_sha256,
            fetched_at=fetched_at,
        )
    finally:
        doc.close()
