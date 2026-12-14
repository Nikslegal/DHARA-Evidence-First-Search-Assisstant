"""Deterministic validation and preparation of evidence from hybrid retrieval."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

from app.core.config import get_settings
from app.schemas.evidence import Citation, EvidenceBundle, EvidenceItem, SourceMetadata
from app.schemas.retrieval import HybridRetrievedChunk
from pydantic import ValidationError


_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$")


def _stable_id(prefix: str, fields: Sequence[object]) -> str:
    payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{prefix}_{digest}"


def _validated_url(raw_url: str | None, allowed_hosts: set[str]) -> str | None:
    if (
        not isinstance(raw_url, str)
        or not raw_url
        or any(ord(character) <= 0x20 or ord(character) == 0x7F for character in raw_url)
    ):
        return None
    try:
        parts = urlsplit(raw_url)
        hostname = parts.hostname
        # Accessing .port validates malformed/out-of-range port syntax.
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme.lower() != "https"
        or not hostname
        or parts.username is not None
        or parts.password is not None
        or not parts.netloc
        or "\\" in parts.netloc
    ):
        return None
    if ":" in parts.netloc and not parts.netloc.rsplit(":", 1)[1]:
        return None
    try:
        normalized_host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    if not _HOST_RE.fullmatch(normalized_host) or not any(
        normalized_host == host or normalized_host.endswith("." + host)
        for host in allowed_hosts
    ):
        return None
    if port not in (None, 443):
        return None
    netloc = normalized_host
    # Fragment is client-side state and is excluded from stable source identity.
    path = parts.path or "/"
    return urlunsplit(("https", netloc, path, parts.query, ""))


def _normalized_allowed_hosts(allowed_hosts: Collection[str] | None) -> set[str]:
    configured = (
        get_settings().crawler_allowed_hosts if allowed_hosts is None else allowed_hosts
    )
    hosts: set[str] = set()
    for value in configured:
        if not isinstance(value, str):
            continue
        try:
            host = value.strip().rstrip(".").encode("idna").decode("ascii").lower()
        except UnicodeError:
            continue
        if _HOST_RE.fullmatch(host):
            hosts.add(host)
    return hosts


def _source_record(
    value: SourceMetadata | Mapping[str, object] | None, document_id: int
) -> tuple[SourceMetadata | None, str | None]:
    if value is None:
        return None, None
    if isinstance(value, SourceMetadata):
        if value.document_id != document_id:
            return None, "metadata_document_id_mismatch"
        return value, None
    try:
        parsed = SourceMetadata.model_validate({"document_id": document_id, **value})
    except ValidationError:
        return None, "invalid_source_metadata"
    if parsed.document_id != document_id:
        return None, "metadata_document_id_mismatch"
    return parsed, None


def _excluded(counts: dict[str, int], reason: str) -> None:
    counts[reason] = counts.get(reason, 0) + 1


def validate_prepared_evidence_bundle(
    bundle: EvidenceBundle,
) -> tuple[dict[str, EvidenceItem], dict[str, Citation]] | None:
    """Validate citable provenance and stable IDs without opening a database.

    This shared boundary check is used by answer generation and claim verification.
    It accepts only bundles that could have been produced by
    :func:`build_evidence_bundle` under the configured host allowlist.
    """
    if not isinstance(bundle, EvidenceBundle):
        return None
    try:
        checked = EvidenceBundle.model_validate(bundle.model_dump())
    except (ValidationError, TypeError, ValueError):
        return None
    if (
        checked.status != "prepared"
        or not checked.evidence
        or not checked.citations
        or checked.abstention_reason is not None
    ):
        return None

    hosts = _normalized_allowed_hosts(None)
    citations: dict[str, Citation] = {}
    for citation in checked.citations:
        if (
            not citation.citation_id
            or citation.citation_id in citations
            or type(citation.document_id) is not int
            or citation.document_id < 1
            or not isinstance(citation.content_sha256, str)
            or not _SHA256_RE.fullmatch(citation.content_sha256)
            or citation.content_sha256 != citation.content_sha256.lower()
            or _validated_url(citation.url, hosts) != citation.url
        ):
            return None
        expected_id = _stable_id(
            "cit", (citation.document_id, citation.url, citation.content_sha256)
        )
        if citation.citation_id != expected_id:
            return None
        citations[citation.citation_id] = citation

    items: dict[str, EvidenceItem] = {}
    seen_chunk_ids: set[int] = set()
    for item in checked.evidence:
        if (
            not item.evidence_id
            or item.evidence_id in items
            or type(item.document_id) is not int
            or item.document_id < 1
            or type(item.chunk_id) is not int
            or item.chunk_id < 1
            or type(item.chunk_index) is not int
            or item.chunk_index < 0
            or item.chunk_id in seen_chunk_ids
            or not item.text.strip()
            or not isinstance(item.content_sha256, str)
            or not _SHA256_RE.fullmatch(item.content_sha256)
            or item.document_id != item.citation.document_id
            or item.content_sha256.lower() != item.citation.content_sha256
            or item.title != item.citation.title
        ):
            return None
        selected_url = _validated_url(item.canonical_url, hosts) or _validated_url(
            item.source_url, hosts
        )
        if selected_url != item.citation.url:
            return None
        expected_id = _stable_id(
            "ev", (item.document_id, item.chunk_id, item.content_sha256.lower())
        )
        if item.evidence_id != expected_id:
            return None
        if citations.get(item.citation.citation_id) != item.citation:
            return None
        seen_chunk_ids.add(item.chunk_id)
        items[item.evidence_id] = item

    if {item.citation.citation_id for item in checked.evidence} != set(citations):
        return None
    return items, citations


def build_evidence_bundle(
    results: Sequence[HybridRetrievedChunk],
    *,
    source_metadata: Mapping[int, SourceMetadata | Mapping[str, object]] | None = None,
    allowed_hosts: Collection[str] | None = None,
    max_evidence: int = 5,
) -> EvidenceBundle:
    """Validate hybrid results and prepare citable chunks in retrieval order.

    Citation IDs hash document ID, normalized selected HTTPS URL, and lower-case
    source SHA-256. Evidence IDs hash document ID, chunk ID, and source SHA-256.
    URL normalization lowercases scheme and IDNA host, removes port 443 and
    fragments, and supplies ``/`` for an empty path; path and query are retained.
    Neither identity includes chunk text. No database is accessed here. No semantic
    support, conflict, or freshness judgement is made here.
    """
    if isinstance(max_evidence, bool) or not isinstance(max_evidence, int) or max_evidence < 1:
        raise ValueError("max_evidence must be a positive integer")
    if not results:
        return EvidenceBundle(status="no_retrieval_results", abstention_reason="no_evidence")

    hosts = _normalized_allowed_hosts(allowed_hosts)
    metadata_map = source_metadata or {}

    evidence: list[EvidenceItem] = []
    citations_by_id: dict[str, Citation] = {}
    seen_chunk_ids: set[int] = set()
    exclusions: dict[str, int] = {}

    for result in results:
        document_id = result.document_id
        chunk_id = result.chunk_id
        if isinstance(document_id, bool) or not isinstance(document_id, int) or document_id < 1:
            _excluded(exclusions, "invalid_document_id")
            continue
        if isinstance(chunk_id, bool) or not isinstance(chunk_id, int) or chunk_id < 1:
            _excluded(exclusions, "invalid_chunk_id")
            continue
        if not isinstance(result.text, str) or not result.text.strip():
            _excluded(exclusions, "empty_chunk_text")
            continue
        if not isinstance(result.content_sha256, str) or not _SHA256_RE.fullmatch(result.content_sha256):
            _excluded(exclusions, "invalid_content_hash")
            continue

        metadata, metadata_rejection = _source_record(
            metadata_map.get(document_id), document_id
        )
        if metadata_rejection:
            _excluded(exclusions, metadata_rejection)
        # Citation URLs must come from this retrieved document/chunk. Supplemental
        # metadata cannot rescue invalid or missing retrieval provenance.
        citation_url = _validated_url(result.canonical_url, hosts) or _validated_url(
            result.source_url, hosts
        )
        if citation_url is None:
            _excluded(exclusions, "invalid_source_url")
            continue

        content_hash = result.content_sha256.lower()
        title = result.title if result.title is not None else (metadata.title if metadata else None)
        if chunk_id in seen_chunk_ids:
            _excluded(exclusions, "duplicate_chunk_id")
            continue
        seen_chunk_ids.add(chunk_id)
        citation_id = _stable_id("cit", (document_id, citation_url, content_hash))
        citation = citations_by_id.get(citation_id)
        if citation is None:
            citation = Citation(
                citation_id=citation_id,
                document_id=document_id,
                title=title,
                url=citation_url,
                content_sha256=content_hash,
            )
            citations_by_id[citation_id] = citation

        evidence.append(
            EvidenceItem(
                evidence_id=_stable_id("ev", (document_id, chunk_id, content_hash)),
                citation=citation,
                document_id=document_id,
                chunk_id=chunk_id,
                chunk_index=result.chunk_index,
                text=result.text,
                source_url=result.source_url,
                final_url=metadata.final_url if metadata else None,
                canonical_url=result.canonical_url,
                title=title,
                category=result.category,
                section_heading=result.section_heading,
                page_number=result.page_number,
                content_sha256=result.content_sha256,
                fetched_at=result.fetched_at,
                published_at=metadata.published_at if metadata else None,
                lastmod=metadata.lastmod if metadata else None,
                last_modified_header=metadata.last_modified_header if metadata else None,
                etag=metadata.etag if metadata else None,
                bm25_rank=result.bm25_rank,
                vector_rank=result.vector_rank,
                bm25_score=result.bm25_score,
                vector_score=result.vector_score,
                rrf_score=result.rrf_score,
                freshness="not_assessed" if metadata and (metadata.published_at or metadata.lastmod or metadata.last_modified_header) else "undated",
            )
        )
        if len(evidence) >= max_evidence:
            break

    if not evidence:
        return EvidenceBundle(
            status="no_citable_evidence",
            abstention_reason="invalid_provenance",
            exclusions=exclusions,
        )
    return EvidenceBundle(
        status="prepared",
        evidence=tuple(evidence),
        citations=tuple(citations_by_id.values()),
        exclusions=exclusions,
    )
