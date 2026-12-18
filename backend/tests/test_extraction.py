"""Offline unit tests for HTML/blog extraction (BS4 + Trafilatura) and PDF extraction (PyMuPDF)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pymupdf
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extraction import html_extractor  # noqa: E402
from app.extraction.html_extractor import extract_html_content  # noqa: E402
from app.extraction.pdf_extractor import extract_pdf_content  # noqa: E402
from app.schemas.crawl import ExtractedContent  # noqa: E402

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

NAVIGATION_HEAVY_HOMEPAGE_FIXTURE = b"""<!DOCTYPE html>
<html><head><title>Services</title></head><body>
  <nav>
    <a>Accounts</a><a>Cards</a><a>Loans</a><a>Deposits</a>
    <a>Support</a><a>Offers</a><a>Login</a><a>Locations</a>
  </nav>
  <main>
    <h1>Explore our services</h1>
    <section>
      <h2>Savings account</h2>
      <p>This section explains account features, eligibility information, and
      the documents a customer should review before choosing an account.</p>
    </section>
    <section>
      <h2>Term deposits</h2>
      <p>Read the product details, available options, terms, and disclosures
      before making a deposit decision.</p>
    </section>
  </main>
  <footer>Repeated footer navigation and site links</footer>
</body></html>
"""

TRAFILATURA_PREFERRED_FIXTURE = b"""<!DOCTYPE html>
<html><head><title>Detailed guide</title></head><body>
  <main>
    <p>This concise guide explains the service requirements and important terms.</p>
    <a>More</a><a>Details</a><a>Learn more</a><a>Continue</a>
  </main>
</body></html>
"""

CHROME_AND_DUPLICATE_PROMO_FIXTURE = b"""<!DOCTYPE html>
<html><head><title>Services</title></head><body>
  <header><a href="/login">Login</a><nav><a>Accounts</a><a>Cards</a></nav></header>
  <main>
    <div class="desktop-menu">
      <a>Accounts</a><a>Cards</a><a>Loans</a><a>Deposits</a>
    </div>
    <div class="mobile-menu">
      <a>Accounts</a><a>Cards</a><a>Loans</a><a>Deposits</a>
    </div>
    <section class="top-searches">
      <h2>TOP SEARCHES</h2><a>Login</a><a>Account balance</a><a>Branch locator</a>
    </section>
    <div hidden><p>Hidden duplicated menu content.</p></div>
    <section class="product-card">
      <h2>Everyday savings account</h2>
      <p>Published rates are listed in the official schedule. Eligibility details
      explain customer requirements and documents to review.</p>
      <a class="cta" href="/savings">Know More</a>
      <button>Apply Now</button>
    </section>
    <section class="product-card">
      <h2>Everyday savings account</h2>
      <p>Published rates are listed in the official schedule. Eligibility details
      explain customer requirements and documents to review.</p>
      <a class="cta" href="/savings">Know More</a>
      <button>Apply Now</button>
    </section>
    <section class="product-card">
      <h2>Everyday savings account</h2>
      <p>In this section, read account notices and service details for a different context.</p>
      <a class="cta" href="/account-details">Learn More</a>
    </section>
  </main>
  <footer>Footer links and repeated product labels</footer>
</body></html>
"""

REPEATED_AU_0101_NAV_FIXTURE = b"""<!DOCTYPE html>
<html><body><main>
  <div class="utility-links"><a href="/netbanking">AU 0101 NetBanking</a>
    <a href="/corporate">Corporate NetBanking</a>
    <a href="/business">AU 0101 Business NetBanking</a>
    <a href="/forex">Forex Card</a></div>
  <div class="utility-links"><a href="/netbanking">AU 0101 NetBanking</a>
    <a href="/corporate">Corporate NetBanking</a>
    <a href="/business">AU 0101 Business NetBanking</a>
    <a href="/forex">Forex Card</a></div>
  <div class="utility-links"><a href="/netbanking">AU 0101 NetBanking</a>
    <a href="/corporate">Corporate NetBanking</a>
    <a href="/business">AU 0101 Business NetBanking</a>
    <a href="/forex">Forex Card</a></div>
  <section><h2>Savings account</h2><p>Customers can review account features,
    applicable rates, eligibility requirements, and important disclosures.</p></section>
</main></body></html>"""

STANDALONE_CTA_FIXTURE = b"""<!DOCTYPE html><html><body><main>
  <p>Closed on 26 January.</p>
  <a href="/account">Know More</a><span>Learn More</span>
  <button>Book Now</button><div class="cta">Apply Now</div>
  <a href="/car-loan">Learn More Car Loan</a>
</main></body></html>"""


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


def test_short_notice_survives_when_trafilatura_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        MINIMAL_HTML_FIXTURE,
        monkeypatch,
        None,
    )

    assert result.extracted_text == "Branch Holiday Notice\nClosed on 26 January."
    assert result.extractor_used == "beautifulsoup_fallback"


def _extract_with_trafilatura_candidate(
    html_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
    candidate: str | None,
) -> ExtractedContent:
    monkeypatch.setattr(
        html_extractor.trafilatura,
        "extract",
        lambda *_args, **_kwargs: candidate,
    )
    return extract_html_content(
        html_bytes,
        source_url="https://fixture.invalid/page",
        final_url="https://fixture.invalid/page",
        category="html",
        content_type="text/html",
        content_sha256=hashlib.sha256(html_bytes).hexdigest(),
        fetched_at=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc),
    )


def test_navigation_heavy_homepage_prefers_substantive_main_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        NAVIGATION_HEAVY_HOMEPAGE_FIXTURE,
        monkeypatch,
        "Accounts\nCards\nLoans\nDeposits\nSupport\nOffers",
    )

    assert result.extractor_used == "beautifulsoup_fallback"
    assert "account features, eligibility information" in result.extracted_text
    assert "available options, terms, and disclosures" in result.extracted_text
    assert "Repeated footer navigation" not in result.extracted_text
    assert result.headings[1].text == "Savings account"


def test_short_nonempty_trafilatura_candidate_is_compared_with_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        HTML_FIXTURE,
        monkeypatch,
        "A short promotional snippet with very little detail.",
    )

    assert result.extractor_used == "beautifulsoup_fallback"
    assert "Eligibility Criteria" in result.extracted_text
    assert result.canonical_url == (
        "https://fixture.invalid/personal-banking/savings-account/digital-savings-account"
    )
    assert result.content_sha256 == hashlib.sha256(HTML_FIXTURE).hexdigest()
    assert result.discovered_pdf_urls[0] == (
        "https://fixture.invalid/docs/digital-savings-mitc.pdf"
    )


def test_fallback_removes_repeated_chrome_but_keeps_distinct_product_contexts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        CHROME_AND_DUPLICATE_PROMO_FIXTURE,
        monkeypatch,
        None,
    )
    text = result.extracted_text

    assert "TOP SEARCHES" not in text
    assert "Account balance" not in text
    assert "Branch locator" not in text
    assert "Login" not in text
    assert "Cards" not in text
    assert "Deposits" not in text
    assert "Footer links" not in text
    assert "Hidden duplicated menu content" not in text
    assert "Know More" not in text
    assert "Apply Now" not in text
    assert "Learn More" not in text
    assert "Published rates are listed in the official schedule." in text
    assert "Eligibility details" in text
    assert "account notices and service details" in text
    # The exact duplicate promo card is suppressed; same product name with a
    # different description/context remains.
    assert text.count("Everyday savings account") == 2


def test_repeated_au_0101_global_navigation_is_removed_but_products_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        REPEATED_AU_0101_NAV_FIXTURE,
        monkeypatch,
        None,
    )

    for utility_link in (
        "AU 0101 NetBanking",
        "Corporate NetBanking",
        "AU 0101 Business NetBanking",
        "Forex Card",
    ):
        assert utility_link not in result.extracted_text
    assert "Savings account" in result.extracted_text
    assert "applicable rates, eligibility requirements" in result.extracted_text


def test_standalone_cta_labels_are_removed_and_useful_short_text_remains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _extract_with_trafilatura_candidate(
        STANDALONE_CTA_FIXTURE,
        monkeypatch,
        None,
    )

    for cta in ("Know More", "Learn More", "Book Now", "Apply Now"):
        assert cta not in result.extracted_text
    assert "Closed on 26 January." in result.extracted_text
    assert "Car Loan" in result.extracted_text


@pytest.mark.parametrize(
    ("html_bytes", "trafilatura_candidate", "expected_extractor"),
    [
        (HTML_FIXTURE, None, "beautifulsoup_fallback"),
        (
            TRAFILATURA_PREFERRED_FIXTURE,
            "A detailed guide explains the service requirements and important terms for customers.",
            "trafilatura",
        ),
        (b"<html><body><main><h1>Title</h1></main></body></html>", None, "none"),
    ],
)
def test_empty_or_lower_quality_candidates_are_handled(
    monkeypatch: pytest.MonkeyPatch,
    html_bytes: bytes,
    trafilatura_candidate: str | None,
    expected_extractor: str,
) -> None:
    result = _extract_with_trafilatura_candidate(
        html_bytes,
        monkeypatch,
        trafilatura_candidate,
    )

    assert result.extractor_used == expected_extractor
    if expected_extractor == "none":
        assert result.extracted_text == ""
        assert result.word_count == 0
        assert [heading.text for heading in result.headings] == ["Title"]


def test_navigation_only_html_has_no_body_but_retains_headings_and_pdf_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html_bytes = b"""<html><head>
      <link rel="canonical" href="https://fixture.invalid/canonical">
    </head><body>
      <nav><a>Accounts</a><a>Cards</a><a>Loans</a></nav>
      <main>
        <h1>Products</h1><h2>Accounts</h2>
        <a href="/docs/terms.pdf">Terms PDF</a>
      </main>
    </body></html>"""
    result = _extract_with_trafilatura_candidate(
        html_bytes,
        monkeypatch,
        "Accounts\nCards\nLoans\nTerms PDF",
    )

    assert result.extracted_text == ""
    assert result.extractor_used == "none"
    assert [heading.text for heading in result.headings] == ["Products", "Accounts"]
    assert result.canonical_url == "https://fixture.invalid/canonical"
    assert result.discovered_pdf_urls == ["https://fixture.invalid/docs/terms.pdf"]


def test_flattened_navigation_text_is_not_accepted_as_body_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html_bytes = b"""<html><body>
      <nav><a>Accounts</a><a>Credit cards</a><a>Personal loans</a>
      <a>Term deposits</a><a>Customer support</a></nav>
      <main><h1>Products</h1></main>
    </body></html>"""
    result = _extract_with_trafilatura_candidate(
        html_bytes,
        monkeypatch,
        "Accounts Credit cards Personal loans Term deposits Customer support",
    )

    assert result.extracted_text == ""
    assert result.extractor_used == "none"
    assert [heading.text for heading in result.headings] == ["Products"]


def test_trafilatura_wins_when_beautifulsoup_only_adds_link_fragments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate = (
        "This concise guide explains the service requirements and important terms."
    )
    result = _extract_with_trafilatura_candidate(
        TRAFILATURA_PREFERRED_FIXTURE,
        monkeypatch,
        candidate,
    )

    assert len(result.extracted_text) < len(
        html_extractor._beautifulsoup_fallback_text(
            TRAFILATURA_PREFERRED_FIXTURE.decode()
        )
    )
    assert result.extracted_text == candidate
    assert result.extractor_used == "trafilatura"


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
