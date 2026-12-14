"""Offline tests for deterministic evidence and citation preparation."""

from __future__ import annotations

from datetime import datetime
import sqlite3

import pytest

from app.evidence.engine import build_evidence_bundle
from app.schemas.evidence import SourceMetadata
from app.schemas.retrieval import HybridRetrievedChunk


STAMP = datetime(2026, 1, 2, 3, 4, 5)
HOSTS = {"au.bank.in"}


def _result(
    chunk_id: int = 12,
    *,
    document_id: int = 8,
    text: str = "Synthetic evidence text",
    source_url: str = "https://www.au.bank.in/source/page",
    canonical_url: str | None = "https://au.bank.in/canonical/page#section",
    content_hash: str = "a" * 64,
    title: str | None = "Source title",
) -> HybridRetrievedChunk:
    return HybridRetrievedChunk(
        chunk_id=chunk_id,
        document_id=document_id,
        chunk_index=chunk_id - 1,
        text=text,
        source_url=source_url,
        canonical_url=canonical_url,
        title=title,
        category="html",
        section_heading="Fees",
        page_number=None,
        content_sha256=content_hash,
        fetched_at=STAMP,
        bm25_rank=2,
        vector_rank=1,
        bm25_score=-0.7,
        vector_score=0.91,
        rrf_score=0.032,
    )


def test_builds_citable_evidence_and_preserves_provenance_and_scores() -> None:
    result = _result()
    bundle = build_evidence_bundle([result], allowed_hosts=HOSTS)

    assert bundle.status == "prepared"
    assert bundle.abstention_reason is None
    item = bundle.evidence[0]
    assert item.document_id == result.document_id
    assert item.chunk_id == result.chunk_id
    assert item.chunk_index == result.chunk_index
    assert item.text == result.text
    assert item.source_url == result.source_url
    assert item.canonical_url == result.canonical_url
    assert item.title == result.title
    assert item.section_heading == result.section_heading
    assert item.bm25_rank == 2 and item.vector_rank == 1
    assert item.bm25_score == -0.7 and item.vector_score == 0.91
    assert item.rrf_score == 0.032
    assert item.citation.url == "https://au.bank.in/canonical/page"
    assert item.evidence_id.startswith("ev_")
    assert item.citation.citation_id.startswith("cit_")
    assert bundle.citations == (item.citation,)
    assert item.claim_support == "not_assessed"
    assert item.conflict_assessment == "not_assessed"


def test_evidence_preparation_never_opens_a_database(monkeypatch) -> None:
    def fail_if_opened(*args, **kwargs):
        raise AssertionError("evidence preparation must not open SQLite")

    monkeypatch.setattr(sqlite3, "connect", fail_if_opened)
    bundle = build_evidence_bundle([_result()], allowed_hosts=HOSTS)
    assert bundle.status == "prepared"


def test_citation_identity_includes_document_identity() -> None:
    first, second = build_evidence_bundle(
        [_result(12, document_id=8), _result(13, document_id=9)],
        allowed_hosts=HOSTS,
    ).evidence
    assert first.citation.url == second.citation.url
    assert first.citation.content_sha256 == second.citation.content_sha256
    assert first.citation.citation_id != second.citation.citation_id


def test_every_evidence_citation_resolves_to_one_identical_bundle_citation() -> None:
    bundle = build_evidence_bundle(
        [_result(12), _result(13), _result(14, document_id=9)],
        allowed_hosts=HOSTS,
    )
    citations_by_id = {citation.citation_id: citation for citation in bundle.citations}
    assert len(citations_by_id) == len(bundle.citations)
    for item in bundle.evidence:
        assert item.citation.citation_id in citations_by_id
        assert item.citation == citations_by_id[item.citation.citation_id]


def test_ids_are_stable_and_change_with_source_content_version() -> None:
    first = build_evidence_bundle([_result()], allowed_hosts=HOSTS).evidence[0]
    repeated = build_evidence_bundle([_result()], allowed_hosts=HOSTS).evidence[0]
    changed = build_evidence_bundle(
        [_result(content_hash="b" * 64)], allowed_hosts=HOSTS
    ).evidence[0]

    assert (first.evidence_id, first.citation.citation_id) == (
        repeated.evidence_id,
        repeated.citation.citation_id,
    )
    assert first.evidence_id != changed.evidence_id
    assert first.citation.citation_id != changed.citation.citation_id


def test_same_source_citation_is_deduplicated_but_chunks_are_retained() -> None:
    bundle = build_evidence_bundle(
        [_result(12), _result(13, text="A different statement from the same page")],
        allowed_hosts=HOSTS,
    )
    assert len(bundle.evidence) == 2
    assert len(bundle.citations) == 1
    assert bundle.evidence[0].citation.citation_id == bundle.evidence[1].citation.citation_id


def test_duplicate_chunk_id_is_not_returned_twice() -> None:
    bundle = build_evidence_bundle(
        [_result(12), _result(12, text="Duplicate row")], allowed_hosts=HOSTS
    )
    assert len(bundle.evidence) == 1
    assert bundle.exclusions == {"duplicate_chunk_id": 1}


def test_missing_title_and_metadata_are_not_invented_and_dates_are_undated() -> None:
    item = build_evidence_bundle(
        [_result(title=None)], source_metadata={}, allowed_hosts=HOSTS
    ).evidence[0]
    assert item.title is None
    assert item.published_at is None
    assert item.lastmod is None
    assert item.last_modified_header is None
    assert item.etag is None
    assert item.freshness == "undated"


@pytest.mark.parametrize(
    "url",
    [
        "http://au.bank.in/page",
        "javascript://au.bank.in/page",
        "https://user:secret@au.bank.in/page",
        "https://au.bank.in.evil.invalid/page",
        "https://evil.invalid/page",
        "https://au.bank.in:bad/page",
        "https://au.bank.in:/page",
        "https://au.bank.in:65536/page",
        "https://au.bank.in:8443/page",
        "https://au.bank.in\\@evil.invalid/page",
        "https://au.bank.in/line\nbreak",
    ],
)
def test_rejects_invalid_or_deceptive_source_and_canonical_urls(url: str) -> None:
    result = _result(source_url=url, canonical_url=None)
    bundle = build_evidence_bundle([result], allowed_hosts=HOSTS)
    assert bundle.status == "no_citable_evidence"
    assert bundle.abstention_reason == "invalid_provenance"


def test_invalid_canonical_falls_back_to_valid_source_url() -> None:
    bundle = build_evidence_bundle(
        [_result(canonical_url="https://au.bank.in.evil.invalid/x")], allowed_hosts=HOSTS
    )
    assert bundle.evidence[0].citation.url == "https://www.au.bank.in/source/page"


def test_exact_host_and_legitimate_subdomain_are_accepted() -> None:
    results = [
        _result(12, source_url="https://au.bank.in/page", canonical_url=None),
        _result(13, source_url="https://docs.au.bank.in/page", canonical_url=None),
    ]
    bundle = build_evidence_bundle(results, allowed_hosts=HOSTS)
    assert [item.citation.url for item in bundle.evidence] == [
        "https://au.bank.in/page",
        "https://docs.au.bank.in/page",
    ]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://au.bank.in/page", "https://au.bank.in/page"),
        ("https://au.bank.in:443/page", "https://au.bank.in/page"),
        ("https://au.bank.in:0443/page", "https://au.bank.in/page"),
    ],
)
def test_default_https_ports_are_accepted_and_normalized(url: str, expected: str) -> None:
    result = _result(source_url=url, canonical_url=None)
    bundle = build_evidence_bundle([result], allowed_hosts=HOSTS)
    assert bundle.evidence[0].citation.url == expected


def test_mismatched_metadata_is_ignored_and_cannot_rescue_candidate_urls() -> None:
    metadata = SourceMetadata(
        document_id=999,
        title="Unrelated title",
        canonical_url="https://au.bank.in/unrelated",
        published_at="2099-01-01",
    )
    valid_own_provenance = build_evidence_bundle(
        [_result(title=None)],
        source_metadata={8: metadata},
        allowed_hosts=HOSTS,
    )
    item = valid_own_provenance.evidence[0]
    assert item.citation.url == "https://au.bank.in/canonical/page"
    assert item.title is None
    assert item.published_at is None
    assert item.freshness == "undated"
    assert valid_own_provenance.exclusions == {"metadata_document_id_mismatch": 1}

    invalid_own_provenance = build_evidence_bundle(
        [_result(source_url="https://untrusted.invalid/x", canonical_url=None)],
        source_metadata={8: metadata},
        allowed_hosts=HOSTS,
    )
    assert invalid_own_provenance.status == "no_citable_evidence"
    assert invalid_own_provenance.exclusions == {
        "metadata_document_id_mismatch": 1,
        "invalid_source_url": 1,
    }


def test_empty_text_and_missing_identity_or_hash_are_excluded() -> None:
    empty = _result(12, text="  \n")
    bad_doc = _result(13).model_copy(update={"document_id": 0})
    bad_chunk = _result(14).model_copy(update={"chunk_id": 0})
    bad_hash = _result(15).model_copy(update={"content_sha256": "not-sha256"})
    bundle = build_evidence_bundle(
        [empty, bad_doc, bad_chunk, bad_hash], allowed_hosts=HOSTS
    )
    assert bundle.status == "no_citable_evidence"
    assert bundle.exclusions == {
        "empty_chunk_text": 1,
        "invalid_document_id": 1,
        "invalid_chunk_id": 1,
        "invalid_content_hash": 1,
    }


def test_empty_results_and_all_invalid_results_have_distinct_abstentions() -> None:
    empty = build_evidence_bundle([], allowed_hosts=HOSTS)
    invalid = build_evidence_bundle(
        [_result(source_url="https://untrusted.invalid/page", canonical_url=None)],
        allowed_hosts=HOSTS,
    )
    assert (empty.status, empty.abstention_reason) == ("no_retrieval_results", "no_evidence")
    assert (invalid.status, invalid.abstention_reason) == (
        "no_citable_evidence",
        "invalid_provenance",
    )


def test_partial_exclusions_and_maximum_selection_keep_retrieval_order() -> None:
    bundle = build_evidence_bundle(
        [
            _result(12, source_url="http://untrusted.invalid/x", canonical_url=None),
            _result(13, text="Second ranked valid chunk"),
            _result(14, text="Third ranked valid chunk"),
        ],
        allowed_hosts=HOSTS,
        max_evidence=1,
    )
    assert bundle.status == "prepared"
    assert [item.chunk_id for item in bundle.evidence] == [13]
    assert bundle.exclusions == {"invalid_source_url": 1}


def test_conflicting_statements_are_retained_without_semantic_judgment() -> None:
    bundle = build_evidence_bundle(
        [
            _result(12, text="Synthetic source says condition A."),
            _result(
                13,
                document_id=9,
                text="Another synthetic source says condition B.",
                source_url="https://docs.au.bank.in/other",
                canonical_url=None,
                content_hash="b" * 64,
            ),
        ],
        allowed_hosts=HOSTS,
    )
    assert len(bundle.evidence) == 2
    assert bundle.conflict_assessment == "not_assessed"
    assert all(item.conflict_assessment == "not_assessed" for item in bundle.evidence)


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_max_evidence_must_be_a_positive_non_boolean_integer(value: object) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        build_evidence_bundle([_result()], allowed_hosts=HOSTS, max_evidence=value)  # type: ignore[arg-type]
