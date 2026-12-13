"""Offline unit tests for HTML/blog extraction (BS4 + Trafilatura) and PDF extraction (PyMuPDF)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pymupdf

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extraction.html_extractor import extract_html_content  # noqa: E402
from app.extraction.pdf_extractor import extract_pdf_content  # noqa: E402

HTML_FIXTURE = b"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>AU Digital Savings Account | AU Small Finance Bank</title>
  <link rel="canonical" href="/personal-banking/savings-account/digital-savings-account" />
</head>
<body>
  <header><nav><a href="/">Home</a><a href="/login">Login</a></nav></header>
  <main>
    <h1>AU Digital Savings Account</h1>
    <p>Open a paperless savings account online using video banking with monthly interest payouts.</p>
    <a href="/docs/digital-savings-mitc.pdf">MITC PDF</a>
    <a href="https://other.example.com/external.pdf">External PDF</a>
    <h2>Key Features</h2>
    <p>Enjoy zero paperwork, instant account activation, and debit card access across India.</p>
    <h3>Eligibility Criteria</h3>
    <p>Indian residents aged 18 years and above with valid PAN and Aadhaar details can apply.</p>
  </main>
  <footer>Copyright AU Small Finance Bank</footer>
</body>
</html>
"""

BLOG_FIXTURE = b"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>How to Use UPI Safely</title>
  <meta property="article:published_time" content="2026-11-03T06:16:43Z" />
  <link rel="canonical" href="https://www.au.bank.in/blogs/upi-safety-guide" />
</head>
<body>
  <article>
    <h1>How to Use UPI Safely</h1>
    <p>Never share your UPI PIN or scan unknown QR codes to receive money into your account.</p>
    <h2>Verify Before Approving</h2>
    <p>Always confirm the recipient name and amount before entering your UPI PIN on any payment app.</p>
  </article>
</body>
</html>
"""

MINIMAL_HTML_FIXTURE = b"""<!DOCTYPE html>
<html>
<head><title>Short Notice</title></head>
<body>
  <main><h1>Branch Holiday Notice</h1><p>Closed on 26 January.</p></main>
</body>
</html>
"""


def _build_sample_pdf_bytes() -> bytes:
    """Create an in-memory multi-page PDF fixture using PyMuPDF."""
    doc = pymupdf.open()
    doc.set_metadata({"title": "Schedule of Charges 2026"})

    page1 = doc.new_page()
    page1.insert_text((72, 72), "Page One: Savings Account Schedule of Charges")
    page2 = doc.new_page()
    page2.insert_text((72, 72), "Page Two: Debit Card Annual Fee Details")

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_extract_html_with_canonical_headings_and_trafilatura() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    sha = hashlib.sha256(HTML_FIXTURE).hexdigest()

    result = extract_html_content(
        HTML_FIXTURE,
        source_url="https://www.au.bank.in/digital-savings",
        final_url="https://www.au.bank.in/personal-banking/savings-account/digital-savings-account",
        category="html",
        content_type="text/html; charset=utf-8",
        content_sha256=sha,
        fetched_at=now,
    )

    assert result.title == "AU Digital Savings Account | AU Small Finance Bank"
    assert (
        result.canonical_url
        == "https://www.au.bank.in/personal-banking/savings-account/digital-savings-account"
    )
    assert [(h.level, h.text) for h in result.headings] == [
        ("h1", "AU Digital Savings Account"),
        ("h2", "Key Features"),
        ("h3", "Eligibility Criteria"),
    ]
    assert "video banking" in result.extracted_text
    assert result.content_sha256 == sha
    assert result.word_count > 10
    assert result.discovered_pdf_urls == [
        "https://www.au.bank.in/docs/digital-savings-mitc.pdf",
        "https://other.example.com/external.pdf",
    ]


def test_extract_blog_captures_published_at_and_content() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    sha = hashlib.sha256(BLOG_FIXTURE).hexdigest()

    result = extract_html_content(
        BLOG_FIXTURE,
        source_url="https://www.au.bank.in/blogs/upi-safety-guide",
        final_url="https://www.au.bank.in/blogs/upi-safety-guide",
        category="blog",
        content_type="text/html",
        content_sha256=sha,
        fetched_at=now,
    )

    assert result.category == "blog"
    assert result.published_at == "2026-11-03T06:16:43Z"
    assert "UPI PIN" in result.extracted_text
    assert result.headings[0].text == "How to Use UPI Safely"


def test_extract_html_uses_beautifulsoup_fallback_for_short_pages() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    result = extract_html_content(
        MINIMAL_HTML_FIXTURE,
        source_url="https://www.au.bank.in/holiday-notice",
        final_url="https://www.au.bank.in/holiday-notice",
        category="html",
        content_type="text/html",
        content_sha256=hashlib.sha256(MINIMAL_HTML_FIXTURE).hexdigest(),
        fetched_at=now,
    )

    assert "Branch Holiday Notice" in result.extracted_text
    assert "Closed on 26 January." in result.extracted_text


def test_extract_pdf_preserves_page_numbers_and_metadata() -> None:
    pdf_bytes = _build_sample_pdf_bytes()
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    sha = hashlib.sha256(pdf_bytes).hexdigest()

    result = extract_pdf_content(
        pdf_bytes,
        source_url="https://www.au.bank.in/docs/charges.pdf",
        final_url="https://www.au.bank.in/docs/charges.pdf",
        content_type="application/pdf",
        content_sha256=sha,
        fetched_at=now,
    )

    assert result.category == "pdf"
    assert result.extractor_used == "pymupdf"
    assert result.title == "Schedule of Charges 2026"
    assert result.page_count == 2
    assert [(p.page_number, p.text) for p in result.pages] == [
        (1, "Page One: Savings Account Schedule of Charges"),
        (2, "Page Two: Debit Card Annual Fee Details"),
    ]
    assert "[Page 1]" in result.extracted_text
    assert "[Page 2]" in result.extracted_text
    assert result.content_sha256 == sha
