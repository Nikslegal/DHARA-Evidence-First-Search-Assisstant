"""HTML and blog content extraction using BeautifulSoup and Trafilatura."""

from __future__ import annotations

from datetime import datetime
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
import trafilatura

from app.crawler.sitemap import normalize_url
from app.schemas.crawl import ExtractedContent, ExtractedHeading

_STRIP_TAGS = ("script", "style", "noscript", "svg", "template", "iframe")
_CHROME_TAGS = ("nav", "footer", "aside")
_MIN_FALLBACK_IMPROVEMENT = 2.0
_FALLBACK_IMPROVEMENT_RATIO = 1.2
_CTA_LABELS = {
    "apply now",
    "book now",
    "express interest",
    "explore all products",
    "explore more",
    "get support",
    "know more",
    "learn more",
    "login",
    "log in",
    "open account",
    "open savings account",
    "read more",
    "sign in",
    "view all",
}
_CTA_PREFIX_RE = re.compile(
    r"^\s*(?:explore all products|express interest|open savings account|"
    r"apply now|book now|explore more|get support|know more|learn more|"
    r"open account|read more|view all)(?:\b|$)\s*[:–—-]?\s*",
    re.IGNORECASE,
)
_BOILERPLATE_CLASS_RE = re.compile(r"breadcrumb|top[-_ ]?search", re.IGNORECASE)
_HIDDEN_CLASS_RE = re.compile(
    r"(?:^|[-_ ])(?:hidden|hide|d-none|invisible)(?:$|[-_ ])", re.IGNORECASE
)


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
    """Extract primary visible text while excluding duplicated page chrome."""
    soup = BeautifulSoup(html_text, "html.parser")

    def classes_and_id(tag: Tag) -> str:
        classes = tag.get("class", [])
        class_text = " ".join(classes) if isinstance(classes, list) else str(classes)
        return f"{class_text} {tag.get('id', '')}"

    def is_hidden(tag: Tag) -> bool:
        if tag.has_attr("hidden") or str(tag.get("aria-hidden", "")).lower() == "true":
            return True
        style = str(tag.get("style", "")).replace(" ", "").lower()
        if any(
            marker in style
            for marker in ("display:none", "visibility:hidden", "content-visibility:hidden")
        ):
            return True
        return any(_HIDDEN_CLASS_RE.search(token) for token in classes_and_id(tag).split())

    for tag in reversed(soup.find_all(True)):
        if tag.name in _STRIP_TAGS or is_hidden(tag):
            tag.decompose()
            continue
        role = tag.get("role", "").lower()
        label = classes_and_id(tag)
        if (
            tag.name in _CHROME_TAGS
            or (tag.name == "header" and not tag.find_parent(["main", "article"]))
            or role in {"navigation", "search"}
            or role == "banner"
            or _BOILERPLATE_CLASS_RE.search(label)
        ):
            tag.decompose()

    # Remove standalone action labels, retaining a meaningful suffix such as a
    # product name in a link label ("Learn More Car Loan" -> "Car Loan").
    for tag in reversed(soup.find_all(True)):
        label = " ".join(tag.get_text(" ", strip=True).split())
        normalized_label = label.casefold()
        class_label = classes_and_id(tag).casefold()
        if not normalized_label:
            continue
        is_leaf = tag.find(True) is None
        is_control = (
            tag.name in {"a", "button"}
            or tag.get("role", "").lower() == "button"
            or re.search(r"\b(?:cta|button|btn)\b", class_label)
        )
        if is_leaf and normalized_label in _CTA_LABELS:
            tag.clear()
            continue
        match = _CTA_PREFIX_RE.match(label) if is_control else None
        if match:
            remainder = label[match.end() :].strip(" :-–—")
            if remainder.casefold().startswith("about "):
                remainder = remainder[6:].strip()
            tag.clear()
            if remainder:
                tag.append(remainder)

    # Responsive menu wrappers are sometimes visually hidden only by CSS.
    for tag in reversed(soup.find_all(True)):
        label = classes_and_id(tag).casefold()
        if not re.search(r"\b(?:desktop|mobile)\b", label):
            continue
        links = tag.find_all("a")
        text = " ".join(tag.stripped_strings)
        text_words = len(text.split())
        link_words = sum(len(link.get_text(" ", strip=True).split()) for link in links)
        is_navigation_wrapper = re.search(
            r"\b(?:menu|nav|navigation|header|links)\b", label
        )
        link_density = link_words / text_words if text_words else 0.0
        if (
            len(links) >= 3
            and link_density >= 0.6
            and (is_navigation_wrapper or (len(links) >= 5 and link_density >= 0.9))
        ):
            tag.decompose()

    # Deduplicate identical sibling content blocks using both visible text and
    # link targets. Different descriptions or destinations remain distinct.
    for parent in list(soup.find_all(True)):
        seen_signatures: set[str] = set()
        for child in list(parent.find_all(recursive=False)):
            if not isinstance(child, Tag) or child.name not in {
                "div",
                "section",
                "article",
                "li",
            }:
                continue
            child_links = child.find_all("a")
            child_words = len(" ".join(child.stripped_strings).split())
            linked_words = sum(
                len(link.get_text(" ", strip=True).split()) for link in child_links
            )
            if (
                len(child_links) >= 3
                and child_words
                and linked_words / child_words >= 0.65
            ):
                # Let the utility-group pass below classify repeated menus.
                continue
            text_signature = " ".join(child.get_text(" ", strip=True).casefold().split())
            link_signature = tuple(
                (
                    " ".join(link.get_text(" ", strip=True).casefold().split()),
                    link.get("href", "").strip(),
                )
                for link in child.find_all("a")
            )
            signature = (text_signature, link_signature)
            if signature and signature in seen_signatures:
                child.decompose()
            elif signature:
                seen_signatures.add(signature)

    # Repeated utility menus may be generic div/ul wrappers without nav classes.
    # Collapse identical link-heavy groups to one copy, keeping their destinations.
    link_blocks: list[tuple[Tag, tuple[tuple[str, str], ...]]] = []
    for tag in soup.find_all(["div", "ul", "ol", "section", "nav", "header"]):
        links = tag.find_all("a")
        if len(links) < 3:
            continue
        block_text = " ".join(tag.stripped_strings)
        total_words = len(block_text.split())
        linked_words = sum(len(link.get_text(" ", strip=True).split()) for link in links)
        if not total_words or linked_words / total_words < 0.65:
            continue
        signature = tuple(
            (
                " ".join(link.get_text(" ", strip=True).casefold().split()),
                link.get("href", "").strip(),
            )
            for link in links
        )
        if signature:
            link_blocks.append((tag, signature))

    minimal_link_blocks = [
        (tag, signature)
        for tag, signature in link_blocks
        if not any(
            other_signature == signature
            and any(parent is tag for parent in other.parents)
            for other, other_signature in link_blocks
            if other is not tag
        )
    ]
    grouped_link_blocks: dict[
        tuple[tuple[str, str], ...], list[Tag]
    ] = {}
    for tag, signature in minimal_link_blocks:
        grouped_link_blocks.setdefault(signature, []).append(tag)

    for signature, blocks in grouped_link_blocks.items():
        # Repeated, link-only groups are global utility navigation (for example,
        # the same NetBanking and Forex Card links rendered in several headers).
        # Remove all copies. For other exact duplicates, retain one block so an
        # identical product card is deduplicated without losing its content.
        utility_navigation = len(blocks) >= 3 and all(
            sum(len(label.split()) for label, _href in signature)
            / max(1, len(" ".join(block.stripped_strings).split()))
            >= 0.9
            for block in blocks
        )
        for block in blocks if utility_navigation else blocks[1:]:
            if block.parent is not None:
                block.decompose()

    # TOP SEARCHES may be a non-semantic search panel outside a <nav>.
    top_search_containers: list[Tag] = []
    seen_container_ids: set[int] = set()
    for heading in soup.find_all(["h1", "h2", "h3", "h4"]):
        if " ".join(heading.get_text(" ", strip=True).split()).casefold() != "top searches":
            continue
        container = heading
        for parent in heading.parents:
            if isinstance(parent, Tag) and parent.name in {"section", "div", "ul"}:
                container = parent
                break
        if id(container) not in seen_container_ids:
            seen_container_ids.add(id(container))
            top_search_containers.append(container)
    for container in top_search_containers:
        container.decompose()

    root = soup.find("main") or soup.find("article") or soup.body or soup
    lines = [
        " ".join(line.split())
        for line in root.get_text("\n", strip=True).splitlines()
    ]
    return "\n".join(line for line in lines if line)


def _content_quality_score(text: str) -> float:
    """Score distinct prose lines, discounting headings and link-like fragments."""
    lines = list(
        dict.fromkeys(
            " ".join(line.split()).casefold()
            for line in text.splitlines()
            if line.strip()
        )
    )
    substantive_words = 0
    for line in lines:
        word_count = len(line.split())
        if word_count >= 5:
            substantive_words += word_count
        elif word_count >= 3 and line.endswith((".", "!", "?", "。", "।")):
            # Keep short complete notices, while menu labels and headings alone
            # remain insufficient evidence of useful page body text.
            substantive_words += word_count

    return substantive_words


def _select_extraction_candidate(
    trafilatura_text: str, fallback_text: str
) -> tuple[str, str]:
    """Prefer a materially better candidate while keeping Trafilatura for close scores."""
    trafilatura_text = trafilatura_text.strip()
    fallback_text = fallback_text.strip()
    trafilatura_score = _content_quality_score(trafilatura_text)
    fallback_score = _content_quality_score(fallback_text)

    trafilatura_usable = bool(trafilatura_text) and trafilatura_score > 0
    fallback_usable = bool(fallback_text) and fallback_score > 0
    if not fallback_usable:
        # Trafilatura may flatten navigation labels into a long line. Require
        # substantive text in the cleaned DOM before accepting either candidate.
        return "", "none"
    if not trafilatura_usable:
        return fallback_text, "beautifulsoup_fallback"

    required_improvement = max(
        _MIN_FALLBACK_IMPROVEMENT,
        trafilatura_score * (_FALLBACK_IMPROVEMENT_RATIO - 1.0),
    )
    if fallback_score - trafilatura_score >= required_improvement:
        return fallback_text, "beautifulsoup_fallback"
    return trafilatura_text, "trafilatura"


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

    fallback_text = _beautifulsoup_fallback_text(html_text)
    extracted_text, extractor_used = _select_extraction_candidate(
        cleaned_traf, fallback_text
    )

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
