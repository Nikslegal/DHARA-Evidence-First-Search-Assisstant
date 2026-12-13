"""HTML and blog content extraction using BeautifulSoup and Trafilatura."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import trafilatura

from app.crawler.sitemap import normalize_url
from app.schemas.crawl import ExtractedContent, ExtractedHeading

_STRIP_TAGS = ("script", "style", "noscript", "svg", "template", "iframe")
_CHROME_TAGS = ("nav", "footer", "aside")


def _extract_canonical_url(soup: BeautifulSoup, final_url: str) -> str | None:
    """Resolve and normalize <link rel='canonical'> if present."""
    link = soup.find("link", rel=lambda val: val and "canonical" in [v.lower() for v in (val if isinstance(val, list) else [val])])
    if link is None:
        return None
    href = link.get("href")
    if not isinstance(href, str) or not href.strip():
        return None
    resolved = urljoin(final_url, href.strip())
    return normalize_url(resolved)


def _extract_title(soup: BeautifulSoup) -> str | None:
    """Extract clean page title from <title>, og:title, or first <h1>."""
    if soup.title and soup.title.string:
        text = " ".join(soup.title.string.split())
        if text:
            return text
    og_title = soup.find("meta", attrs={"property": "og:title"})
    if og_title and isinstance(og_title.get("content"), str):
        text = " ".join(og_title["content"].split())
        if text:
            return text
    h1 = soup.find("h1")
    if h1:
        text = " ".join(h1.get_text(" ", strip=True).split())
        if text:
            return text
    return None


def _extract_linked_pdf_urls(soup: BeautifulSoup, final_url: str) -> list[str]:
    """Extract normalized, deduplicated PDF URLs linked from HTML anchor/embed tags."""
    candidates: list[str] = []
    seen: set[str] = set()

    tag_attrs = (
        ("a", "href"),
        ("iframe", "src"),
        ("embed", "src"),
        ("object", "data"),
    )
    for tag_name, attr_name in tag_attrs:
        for tag in soup.find_all(tag_name):
            raw_ref = tag.get(attr_name)
            if not isinstance(raw_ref, str):
                continue
            cleaned_ref = raw_ref.strip()
            if not cleaned_ref or cleaned_ref.startswith(("javascript:", "mailto:", "tel:", "#")):
                continue
            resolved = urljoin(final_url, cleaned_ref)
            parts = urlsplit(resolved)
            if parts.scheme.lower() not in {"http", "https"}:
                continue
            if not parts.path.lower().endswith(".pdf"):
                continue
            normalized = normalize_url(resolved)
            if normalized not in seen:
                seen.add(normalized)
                candidates.append(normalized)

    return candidates
def _extract_headings(soup: BeautifulSoup) -> list[ExtractedHeading]:
    """Extract ordered h1-h4 headings with normalized whitespace."""
    headings: list[ExtractedHeading] = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
        text = " ".join(tag.get_text(" ", strip=True).split())
        if text:
            headings.append(ExtractedHeading(level=tag.name.lower(), text=text))
    return headings


def _extract_published_at(soup: BeautifulSoup, html_text: str, final_url: str) -> str | None:
    """Extract publication timestamp metadata (especially for blog posts)."""
    for attr_name, attr_val in (
        ("property", "article:published_time"),
        ("name", "pubdate"),
        ("name", "publish-date"),
        ("name", "date"),
    ):
        meta = soup.find("meta", attrs={attr_name: attr_val})
        if meta and isinstance(meta.get("content"), str) and meta["content"].strip():
            return meta["content"].strip()

    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag and isinstance(time_tag.get("datetime"), str) and time_tag["datetime"].strip():
        return time_tag["datetime"].strip()

    meta_doc = trafilatura.extract_metadata(html_text, default_url=final_url)
    if meta_doc is not None and getattr(meta_doc, "date", None):
        return str(meta_doc.date)
    return None


def _beautifulsoup_fallback_text(html_text: str) -> str:
    """Extract cleaned visible text using BeautifulSoup when Trafilatura yields little text."""
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup.find_all(_STRIP_TAGS):
        tag.decompose()
    for tag in soup.find_all(_CHROME_TAGS):
        tag.decompose()

    root = soup.find("main") or soup.find("article") or soup.body or soup
    lines = [
        " ".join(line.split())
        for line in root.get_text("\n", strip=True).splitlines()
    ]
    return "\n".join(line for line in lines if line)


def extract_html_content(
    html_bytes: bytes,
    *,
    source_url: str,
    final_url: str,
    category: str,
    content_type: str,
    content_sha256: str,
    fetched_at: datetime,
) -> ExtractedContent:
    """Extract structured title, headings, canonical URL, and body text from HTML/blog bytes."""
    html_text = html_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html_text, "html.parser")

    title = _extract_title(soup)
    canonical_url = _extract_canonical_url(soup, final_url)
    headings = _extract_headings(soup)
    published_at = _extract_published_at(soup, html_text, final_url)
    discovered_pdf_urls = _extract_linked_pdf_urls(soup, final_url)

    trafilatura_text = trafilatura.extract(
        html_text,
        url=final_url,
        include_comments=False,
        include_tables=True,
        favor_precision=(category != "blog"),
        favor_recall=(category == "blog"),
        output_format="txt",
    )
    cleaned_traf = (trafilatura_text or "").strip()

    if len(cleaned_traf) >= 40:
        extracted_text = cleaned_traf
        extractor_used = "trafilatura+beautifulsoup"
    else:
        fallback_text = _beautifulsoup_fallback_text(html_text)
        if len(fallback_text) > len(cleaned_traf):
            extracted_text = fallback_text
            extractor_used = "beautifulsoup_fallback"
        else:
            extracted_text = cleaned_traf
            extractor_used = "trafilatura+beautifulsoup"

    word_count = len(extracted_text.split()) if extracted_text else 0

    return ExtractedContent(
        source_url=source_url,
        final_url=final_url,
        canonical_url=canonical_url,
        category=category,
        content_type=content_type,
        title=title,
        headings=headings,
        published_at=published_at,
        extracted_text=extracted_text,
        extractor_used=extractor_used,
        word_count=word_count,
        page_count=None,
        pages=[],
        discovered_pdf_urls=discovered_pdf_urls,
        content_sha256=content_sha256,
        fetched_at=fetched_at,
    )
