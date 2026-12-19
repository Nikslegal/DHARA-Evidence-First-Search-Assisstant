"""Ingestion pipeline orchestrating batched crawling, extraction, and SQLite checkpoints."""

from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Callable
from uuid import uuid4

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.crawler.fetcher import PerHostRateLimiter, fetch_url
from app.crawler.robots import RobotsDocument, fetch_robots_txt, parse_robots_txt
from app.crawler.sitemap import classify_url, evaluate_url_scope, normalize_url
from app.crawler.transport import configured_response_limit
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.extraction.html_extractor import extract_html_content
from app.extraction.pdf_extractor import extract_pdf_content
from app.models.crawl import CrawlRunCheckpoint, CrawlUrlState, CrawledDocument, DocumentPage
from app.schemas.crawl import CrawlRunSummary, ExtractedContent


def load_robots_for_crawl(
    *,
    base_url: str,
    user_agent: str,
    robots_file: Path | None = None,
    fetch_robots: bool = True,
    timeout: float = 20.0,
    max_response_bytes: int | None = None,
    client: httpx.Client | None = None,
    allowed_hosts: set[str] | None = None,
) -> RobotsDocument:
    """Load robots.txt from a local file or live endpoint before crawling."""
    max_response_bytes = configured_response_limit(max_response_bytes)
    if robots_file is not None and robots_file.is_file():
        return parse_robots_txt(
            robots_file.read_text(encoding="utf-8"),
            source_url=str(robots_file),
            final_url=str(robots_file),
            status_code=200,
        )

    robots_url = base_url.rstrip("/") + "/robots.txt"
    if fetch_robots:
        return fetch_robots_txt(
            robots_url,
            user_agent=user_agent,
            timeout=timeout,
            client=client,
            allowed_hosts=allowed_hosts,
            max_response_bytes=max_response_bytes,
        )

    return RobotsDocument(
        source_url=robots_url,
        final_url=robots_url,
        status_code=None,
        content_type=None,
        raw_text="",
        error="robots_not_loaded",
    )


def sync_inventory_to_db(
    session: Session,
    inventory_csv_path: Path,
    *,
    allowed_hosts: set[str],
    robots_doc: RobotsDocument,
    user_agent: str,
) -> dict[str, int]:
    """Load sitemap_inventory.csv into crawl_urls while enforcing eligibility and exclusions."""
    existing_urls = {
        row.normalized_url: row
        for row in session.scalars(select(CrawlUrlState)).all()
    }
    inserted = 0
    skipped_marked = 0

    with inventory_csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            norm_url = normalize_url(row["normalized_url"])
            inv_eligible = row.get("eligible", "false").lower() == "true"
            resource_type, _, category = classify_url(norm_url)
            scope_ok, scope_reasons, _, _ = evaluate_url_scope(
                norm_url,
                allowed_hosts=allowed_hosts,
                robots_doc=robots_doc,
                user_agent=user_agent,
                resource_type=resource_type,
            )

            final_eligible = inv_eligible and scope_ok
            status = "pending" if final_eligible else "skipped"
            reason = None if final_eligible else (row.get("exclusion_reasons") or ";".join(scope_reasons))

            existing = existing_urls.get(norm_url)
            if existing is None:
                url_state = CrawlUrlState(
                    normalized_url=norm_url,
                    original_url=row.get("original_url") or norm_url,
                    category=row.get("category") or category,
                    sitemap_source=row.get("sitemap_source") or "",
                    lastmod=row.get("lastmod") or None,
                    status=status,
                    status_reason=reason,
                )
                session.add(url_state)
                existing_urls[norm_url] = url_state
                inserted += 1
                if status == "skipped":
                    skipped_marked += 1
            elif not final_eligible and existing.status in {"pending", "success"}:
                existing.status = "skipped"
                existing.status_reason = reason
                skipped_marked += 1

    session.commit()
    return {"inserted": inserted, "skipped_marked": skipped_marked}


def _upsert_extracted_document(
    session: Session,
    url_state: CrawlUrlState,
    extracted: ExtractedContent,
) -> None:
    """Persist extracted HTML/blog/PDF document and any PDF pages into SQLite."""
    headings_json = json.dumps(
        [h.model_dump() for h in extracted.headings],
        ensure_ascii=False,
    )
    existing_doc = session.scalar(
        select(CrawledDocument).where(CrawledDocument.normalized_url == url_state.normalized_url)
    )

    if existing_doc is None:
        doc = CrawledDocument(
            normalized_url=url_state.normalized_url,
            source_url=extracted.source_url,
            final_url=extracted.final_url,
            canonical_url=extracted.canonical_url,
            category=extracted.category,
            content_type=extracted.content_type,
            title=extracted.title,
            headings_json=headings_json,
            published_at=extracted.published_at,
            extracted_text=extracted.extracted_text,
            extractor_used=extracted.extractor_used,
            word_count=extracted.word_count,
            page_count=extracted.page_count,
            content_sha256=extracted.content_sha256,
            fetched_at=extracted.fetched_at,
        )
        session.add(doc)
        session.flush()
    else:
        doc = existing_doc
        doc.source_url = extracted.source_url
        doc.final_url = extracted.final_url
        doc.canonical_url = extracted.canonical_url
        doc.category = extracted.category
        doc.content_type = extracted.content_type
        doc.title = extracted.title
        doc.headings_json = headings_json
        doc.published_at = extracted.published_at
        doc.extracted_text = extracted.extracted_text
        doc.extractor_used = extracted.extractor_used
        doc.word_count = extracted.word_count
        doc.page_count = extracted.page_count
        doc.content_sha256 = extracted.content_sha256
        doc.fetched_at = extracted.fetched_at
        doc.pages.clear()
        session.flush()

    for page in extracted.pages:
        session.add(
            DocumentPage(
                document_id=doc.id,
                page_number=page.page_number,
                text=page.text,
            )
        )


def _is_pdf_response(url: str, content_type: str | None, content_bytes: bytes) -> bool:
    """Detect PDF responses via content-type, URL extension, or %PDF magic header."""
    ct = (content_type or "").lower()
    return (
        "application/pdf" in ct
        or url.lower().split("?", 1)[0].endswith(".pdf")
        or content_bytes.startswith(b"%PDF")
    )


_ACCESS_BLOCK_REASONS = {
    "http_403_cf_mitigated_challenge",
    "http_403",
    "http_401",
}

_SOFT_404_TEXT_PATTERNS = (
    re.compile(
        r"\b(?:the )?requested page (?:does not exist|doesn't exist|no longer exists|"
        r"could not be found|was not found)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bthe page (?:you are looking for|you requested) "
        r"(?:does not exist|doesn't exist|no longer exists|could not be found|was not found)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:we could not find|we couldn't find|we cannot find|we can't find) "
        r"(?:the )?(?:requested )?page\b",
        re.IGNORECASE,
    ),
)


def _soft_404_reason(
    extracted: ExtractedContent,
    *,
    requested_url: str | None = None,
    final_url: str | None = None,
) -> str | None:
    """Return a narrow soft-404 reason for unmistakable HTML not-found pages."""
    homepage = "https://www.au.bank.in/"
    if requested_url is not None and final_url is not None:
        requested = normalize_url(requested_url)
        final = normalize_url(final_url)
        if requested != homepage and final == homepage:
            return "soft_404:redirected_to_homepage"

    normalized_title = " ".join((extracted.title or "").casefold().split())
    if normalized_title == "404":
        return "soft_404:title_404"

    body_text = " ".join(extracted.extracted_text.split())
    if any(pattern.search(body_text) for pattern in _SOFT_404_TEXT_PATTERNS):
        return "soft_404:not_found_message"
    return None


def _enqueue_discovered_pdfs(
    session: Session,
    pdf_urls: list[str],
    *,
    source_url: str,
    allowed_hosts: set[str],
    robots_doc: RobotsDocument,
    user_agent: str,
) -> tuple[int, int]:
    """Queue newly discovered public PDF links into crawl_urls after scope validation."""
    queued = 0
    skipped = 0

    for pdf_url in pdf_urls:
        norm_pdf = normalize_url(pdf_url)
        if session.get(CrawlUrlState, norm_pdf) is not None:
            continue

        scope_ok, scope_reasons, _, _ = evaluate_url_scope(
            norm_pdf,
            allowed_hosts=allowed_hosts,
            robots_doc=robots_doc,
            user_agent=user_agent,
            resource_type="pdf",
        )
        session.add(
            CrawlUrlState(
                normalized_url=norm_pdf,
                original_url=pdf_url,
                category="pdf",
                sitemap_source=f"linked_from:{source_url}",
                lastmod=None,
                status="pending" if scope_ok else "skipped",
                status_reason=None if scope_ok else ";".join(scope_reasons),
            )
        )
        if scope_ok:
            queued += 1
        else:
            skipped += 1

    return queued, skipped


def _classify_run_status(
    *,
    processed_in_run: int,
    success_in_run: int,
    failed_in_run: int,
    failure_reasons: Counter[str],
    db_counts: dict[str, int],
) -> str:
    """Return an honest run outcome distinguishing success, partial failure, and access blocks."""
    if processed_in_run > 0:
        if (
            success_in_run == 0
            and failed_in_run > 0
            and failure_reasons
            and all(reason in _ACCESS_BLOCK_REASONS for reason in failure_reasons)
        ):
            return "blocked_by_website_access"
        if failed_in_run > 0:
            return "completed_with_failures"
        if success_in_run > 0:
            return "completed_successfully"
        return "completed_with_failures"

    if db_counts["success"] == 0 and db_counts["failed"] > 0 and db_counts["pending"] == 0:
        return "blocked_by_website_access"
    return "no_pending_urls"


def _count_db_statuses(session: Session) -> dict[str, int]:
    """Return aggregate counts grouped by status in crawl_urls."""
    rows = session.execute(
        select(CrawlUrlState.status, func.count()).group_by(CrawlUrlState.status)
    ).all()
    counts = {status: count for status, count in rows}
    total = sum(counts.values())
    return {
        "total": total,
        "success": counts.get("success", 0),
        "failed": counts.get("failed", 0),
        "skipped": counts.get("skipped", 0),
        "pending": counts.get("pending", 0),
    }


def run_crawl_pipeline(
    *,
    mode: str,
    db_path: Path,
    inventory_csv_path: Path,
    base_url: str = "https://www.au.bank.in/",
    user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)",
    allowed_hosts: set[str] | None = None,
    limit: int | None = None,
    batch_size: int = 25,
    timeout_seconds: float = 20.0,
    max_response_bytes: int | None = None,
    request_delay_seconds: float = 0.75,
    max_retries: int = 3,
    backoff_base_seconds: float = 1.0,
    max_retry_after_seconds: float = 60.0,
    robots_file: Path | None = None,
    fetch_robots: bool = True,
    summary_json_path: Path | None = None,
    client: httpx.Client | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> CrawlRunSummary:
    """Execute smoke, full, or resume crawling with per-batch SQLite checkpointing."""
    if mode not in {"smoke", "full", "resume"}:
        raise ValueError(f"Unsupported crawl mode: {mode}")
    max_response_bytes = configured_response_limit(max_response_bytes)

    effective_allowed_hosts = {h.lower() for h in (allowed_hosts or {"www.au.bank.in", "au.bank.in"})}
    effective_sleep = sleep_fn if sleep_fn is not None else __import__("time").sleep

    engine = create_sqlite_engine(db_path)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=False,
        headers={"User-Agent": user_agent},
    )

    try:
        robots_doc = load_robots_for_crawl(
            base_url=base_url,
            user_agent=user_agent,
            robots_file=robots_file,
            fetch_robots=fetch_robots,
            timeout=timeout_seconds,
            client=active_client,
            allowed_hosts=effective_allowed_hosts,
            max_response_bytes=max_response_bytes,
        )

        rate_limiter = PerHostRateLimiter(
            request_delay_seconds,
            sleep_fn=effective_sleep,
        )

        with SessionLocal() as session:
            if mode in {"smoke", "full"} or not session.scalar(select(func.count()).select_from(CrawlUrlState)):
                sync_inventory_to_db(
                    session,
                    inventory_csv_path,
                    allowed_hosts=effective_allowed_hosts,
                    robots_doc=robots_doc,
                    user_agent=user_agent,
                )

            initial_pending_count = session.scalar(
                select(func.count()).select_from(CrawlUrlState).where(CrawlUrlState.status == "pending")
            ) or 0
            remaining_budget: int | None = (
                (limit if limit is not None else 10) if mode == "smoke" else limit
            )
            initial_target = (
                min(initial_pending_count, remaining_budget)
                if remaining_budget is not None
                else initial_pending_count
            )

            run_id = f"{mode}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
            checkpoint = CrawlRunCheckpoint(
                run_id=run_id,
                mode=mode,
                status="running",
                total_target_urls=initial_target,
                processed_count=0,
                success_count=0,
                failed_count=0,
                skipped_count=0,
                last_batch_number=0,
            )
            session.add(checkpoint)
            session.commit()

            effective_batch_size = max(1, batch_size)
            batches_completed = 0
            discovered_pdfs_queued = 0
            discovered_pdfs_skipped = 0
            failure_reasons: Counter[str] = Counter()

            while True:
                batch_limit = (
                    min(effective_batch_size, remaining_budget)
                    if remaining_budget is not None
                    else effective_batch_size
                )
                if batch_limit <= 0:
                    break

                batch_rows = session.scalars(
                    select(CrawlUrlState)
                    .where(CrawlUrlState.status == "pending")
                    .order_by(CrawlUrlState.normalized_url)
                    .limit(batch_limit)
                ).all()
                if not batch_rows:
                    break

                batches_completed += 1

                for url_state in batch_rows:
                    fetch_res = fetch_url(
                        url_state.normalized_url,
                        client=active_client,
                        robots_doc=robots_doc,
                        allowed_hosts=effective_allowed_hosts,
                        user_agent=user_agent,
                        rate_limiter=rate_limiter,
                        max_retries=max_retries,
                        backoff_base_seconds=backoff_base_seconds,
                        max_retry_after_seconds=max_retry_after_seconds,
                        max_response_bytes=max_response_bytes,
                        etag=url_state.etag,
                        last_modified_header=url_state.last_modified_header,
                        sleep_fn=effective_sleep,
                    )

                    url_state.http_status = fetch_res.http_status
                    url_state.final_url = fetch_res.final_url
                    url_state.content_type = fetch_res.content_type
                    url_state.retry_count = fetch_res.retry_count
                    url_state.fetched_at = fetch_res.fetched_at

                    if fetch_res.outcome == "skipped":
                        url_state.status = "skipped"
                        url_state.status_reason = fetch_res.reason
                        checkpoint.skipped_count += 1
                    elif fetch_res.outcome == "failed":
                        url_state.status = "failed"
                        url_state.status_reason = fetch_res.reason
                        failure_reasons[fetch_res.reason] += 1
                        checkpoint.failed_count += 1
                    else:
                        content_type = fetch_res.content_type or "text/html"
                        try:
                            is_html_response = False
                            if _is_pdf_response(fetch_res.final_url, content_type, fetch_res.content_bytes):
                                extracted = extract_pdf_content(
                                    fetch_res.content_bytes,
                                    source_url=url_state.normalized_url,
                                    final_url=fetch_res.final_url,
                                    content_type=content_type,
                                    content_sha256=fetch_res.content_sha256 or "",
                                    fetched_at=fetch_res.fetched_at,
                                )
                            elif "html" in content_type.lower() or "xhtml" in content_type.lower() or not content_type:
                                is_html_response = True
                                extracted = extract_html_content(
                                    fetch_res.content_bytes,
                                    source_url=url_state.normalized_url,
                                    final_url=fetch_res.final_url,
                                    category=url_state.category,
                                    content_type=content_type,
                                    content_sha256=fetch_res.content_sha256 or "",
                                    fetched_at=fetch_res.fetched_at,
                                )
                            else:
                                url_state.status = "skipped"
                                url_state.status_reason = f"unsupported_content_type:{content_type}"
                                checkpoint.skipped_count += 1
                                checkpoint.processed_count += 1
                                continue

                            soft_404_reason = (
                                _soft_404_reason(
                                    extracted,
                                    requested_url=url_state.normalized_url,
                                    final_url=fetch_res.final_url,
                                )
                                if is_html_response
                                else None
                            )
                            if soft_404_reason is not None:
                                # A prior crawl may have stored this URL before its
                                # response became a soft-404. Remove that document
                                # and its dependent pages/chunks so indexing cannot
                                # continue to publish it as evidence.
                                existing_doc = session.scalar(
                                    select(CrawledDocument).where(
                                        CrawledDocument.normalized_url
                                        == url_state.normalized_url
                                    )
                                )
                                if existing_doc is not None:
                                    session.delete(existing_doc)
                                url_state.status = "skipped"
                                url_state.status_reason = soft_404_reason
                                url_state.canonical_url = extracted.canonical_url
                                url_state.content_sha256 = fetch_res.content_sha256
                                url_state.etag = fetch_res.etag
                                url_state.last_modified_header = (
                                    fetch_res.last_modified_header
                                )
                                checkpoint.skipped_count += 1
                                checkpoint.processed_count += 1
                                continue

                            _upsert_extracted_document(session, url_state, extracted)
                            if extracted.discovered_pdf_urls:
                                q_cnt, s_cnt = _enqueue_discovered_pdfs(
                                    session,
                                    extracted.discovered_pdf_urls,
                                    source_url=url_state.normalized_url,
                                    allowed_hosts=effective_allowed_hosts,
                                    robots_doc=robots_doc,
                                    user_agent=user_agent,
                                )
                                discovered_pdfs_queued += q_cnt
                                discovered_pdfs_skipped += s_cnt
                                if remaining_budget is None and q_cnt > 0:
                                    checkpoint.total_target_urls += q_cnt

                            url_state.status = "success"
                            url_state.status_reason = "ok"
                            url_state.canonical_url = extracted.canonical_url
                            url_state.content_sha256 = fetch_res.content_sha256
                            url_state.etag = fetch_res.etag
                            url_state.last_modified_header = fetch_res.last_modified_header
                            checkpoint.success_count += 1
                        except Exception:
                            # Exception text may contain document content or local paths.
                            reason = "extraction_failed"
                            url_state.status = "failed"
                            url_state.status_reason = reason
                            failure_reasons[reason] += 1
                            checkpoint.failed_count += 1

                    checkpoint.processed_count += 1

                if remaining_budget is not None:
                    remaining_budget -= len(batch_rows)

                checkpoint.last_batch_number = batches_completed
                session.commit()

            db_counts = _count_db_statuses(session)
            checkpoint.status = _classify_run_status(
                processed_in_run=checkpoint.processed_count,
                success_in_run=checkpoint.success_count,
                failed_in_run=checkpoint.failed_count,
                failure_reasons=failure_reasons,
                db_counts=db_counts,
            )
            session.commit()

            run_summary = CrawlRunSummary(
                run_id=run_id,
                mode=mode,
                status=checkpoint.status,
                db_path=str(db_path),
                batches_completed=batches_completed,
                processed_in_run=checkpoint.processed_count,
                success_in_run=checkpoint.success_count,
                failed_in_run=checkpoint.failed_count,
                skipped_in_run=checkpoint.skipped_count,
                total_db_urls=db_counts["total"],
                db_success_total=db_counts["success"],
                db_failed_total=db_counts["failed"],
                db_skipped_total=db_counts["skipped"],
                db_pending_total=db_counts["pending"],
                discovered_pdfs_queued=discovered_pdfs_queued,
                discovered_pdfs_skipped=discovered_pdfs_skipped,
                failure_reason_counts=dict(sorted(failure_reasons.items())),
            )

            if summary_json_path is not None:
                summary_json_path.parent.mkdir(parents=True, exist_ok=True)
                summary_payload: dict[str, Any] = run_summary.model_dump()
                summary_payload["completed_at"] = datetime.now(timezone.utc).isoformat()
                summary_json_path.write_text(
                    json.dumps(summary_payload, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )

            return run_summary
    finally:
        engine.dispose()
        if owns_client:
            active_client.close()
