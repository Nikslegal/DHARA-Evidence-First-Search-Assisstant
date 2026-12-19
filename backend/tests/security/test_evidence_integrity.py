"""Offline tests for evidence IDs, citation provenance, quotes, and abstention."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.evidence.engine import build_evidence_bundle
from app.generation.engine import InvalidAnswerOutputError, generate_answer
from app.llm.provider import GenerationRequest, GenerationResult
from app.schemas.answer import AnswerClaim, AnswerRequest, AnswerResponse
from app.schemas.retrieval import HybridRetrievedChunk
from app.verification.engine import VerificationError, verify_answer_claims


def _bundle(*texts: str):
    chunks = [
        HybridRetrievedChunk(
            chunk_id=index + 1,
            document_id=index + 10,
            chunk_index=0,
            text=text,
            source_url=f"https://www.au.bank.in/security-evidence/{index}",
            canonical_url=None,
            title="Synthetic evidence fixture",
            category="html",
            section_heading=None,
            page_number=None,
            content_sha256=f"{index + 1:064x}",
            fetched_at=datetime(2026, 1, 2),
            bm25_rank=index + 1,
            vector_rank=index + 1,
            bm25_score=-0.2,
            vector_score=0.8,
            rrf_score=0.03,
        )
        for index, text in enumerate(texts)
    ]
    return build_evidence_bundle(chunks, allowed_hosts={"www.au.bank.in"})


class StaticProvider:
    def __init__(self, value: dict[str, object]) -> None:
        self.value = value
        self.requests: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.requests.append(request)
        return GenerationResult(text=json.dumps(self.value), model="offline-fixture")


def _answer(bundle, *, evidence_ids: tuple[str, ...] | None = None) -> AnswerResponse:
    referenced_ids = evidence_ids or (bundle.evidence[0].evidence_id,)
    evidence_by_id = {item.evidence_id: item for item in bundle.evidence}
    referenced_items = [evidence_by_id[evidence_id] for evidence_id in referenced_ids]
    citations = tuple(
        {
            item.citation.citation_id: item.citation
            for item in referenced_items
        }.values()
    )
    claim = AnswerClaim(
        claim_id="c1",
        text="A synthetic claim about the excerpt.",
        evidence_ids=referenced_ids,
        citation_ids=tuple(citation.citation_id for citation in citations),
    )
    return AnswerResponse(
        query="Synthetic security question",
        requested_language="english",
        response_language="english",
        status="answered",
        answer=claim.text,
        claims=(claim,),
        citations=citations,
    )


def _assessment(
    status: str,
    *,
    supporting: tuple[str, ...] = (),
    contradicting: tuple[str, ...] = (),
    quotes: tuple[dict[str, object], ...] | None = None,
) -> dict[str, object]:
    if quotes is None:
        quotes = tuple({"e": evidence_id, "n": 0} for evidence_id in supporting) if status == "supported" else ()
    return {"a": [{
        "c": "c1",
        "s": {"supported": "s", "contradicted": "c", "insufficient": "i"}[status],
        "x": list(contradicting),
        "q": list(quotes),
    }]}


def test_generation_rejects_unknown_evidence_ids() -> None:
    bundle = _bundle("Actual synthetic source text.")
    provider = StaticProvider(
        {
            "status": "answered",
            "language": "english",
            "abstention_reason": None,
            "claims": [
                {
                    "claim_id": "c1",
                    "text": "Claim with unknown evidence.",
                    "evidence_ids": ["ev_not_supplied"],
                }
            ],
        }
    )

    try:
        asyncio.run(
            generate_answer(
                AnswerRequest(query="Synthetic question"),
                bundle,
                provider=provider,
            )
        )
    except InvalidAnswerOutputError as exc:
        assert "unknown evidence IDs" in str(exc)
    else:
        raise AssertionError("an unknown evidence ID must be rejected")


def test_fabricated_source_reference_invalidates_the_evidence_bundle() -> None:
    bundle = _bundle("Synthetic source excerpt.")
    citation = bundle.citations[0].model_copy(
        update={"url": "https://untrusted.invalid/fabricated-source"}
    )
    item = bundle.evidence[0].model_copy(update={"citation": citation})
    tampered = bundle.model_copy(
        update={"evidence": (item,), "citations": (citation,)}
    )
    provider = StaticProvider({})

    response = asyncio.run(
        generate_answer(
            AnswerRequest(query="Synthetic question"),
            tampered,
            provider=provider,
        )
    )

    assert response.status == "abstained"
    assert response.abstention_reason == "invalid_evidence_bundle"
    assert provider.requests == []


def test_invalid_citation_id_is_rejected_before_verifier_call() -> None:
    bundle = _bundle("Synthetic source excerpt.")
    answer = _answer(bundle)
    invalid_claim = answer.claims[0].model_copy(update={"citation_ids": ("cit_forged",)})
    invalid_answer = AnswerResponse.model_construct(
        **{
            **answer.model_dump(),
            "claims": (invalid_claim,),
            "citations": (),
        }
    )
    verifier = StaticProvider(
        _assessment("supported", supporting=(bundle.evidence[0].evidence_id,))
    )

    try:
        result = asyncio.run(verify_answer_claims(invalid_answer, bundle, verifier=verifier))
    except VerificationError:
        result = None

    assert result is None or result.answer.status == "abstained"
    assert verifier.requests == []


def test_fabricated_verifier_quote_rejects_claim_and_abstains() -> None:
    bundle = _bundle("The actual synthetic source quotation.")
    item = bundle.evidence[0]
    verifier = StaticProvider(
        _assessment(
            "supported",
            supporting=(item.evidence_id,),
            quotes=(
                {"e": item.evidence_id, "n": 99},
            ),
        )
    )

    result = asyncio.run(
        verify_answer_claims(_answer(bundle), bundle, verifier=verifier)
    )

    assert result.answer.status == "abstained"
    assert result.claim_results[0].status == "not_assessed"
    assert result.accepted_claims == ()


def test_unsupported_claim_is_not_exposed_as_an_answer() -> None:
    bundle = _bundle("An unrelated synthetic excerpt.")
    item = bundle.evidence[0]
    verifier = StaticProvider(
        _assessment("insufficient", supporting=())
    )

    result = asyncio.run(
        verify_answer_claims(_answer(bundle), bundle, verifier=verifier)
    )

    assert result.answer.status == "abstained"
    assert result.answer.claims == ()
    assert result.unresolved_claims[0].evidence_ids == (item.evidence_id,)


def test_conflicting_evidence_causes_abstention() -> None:
    bundle = _bundle("Synthetic source A says condition A.", "Synthetic source B says condition B.")
    first, second = bundle.evidence
    answer = _answer(bundle, evidence_ids=(first.evidence_id, second.evidence_id))
    verifier = StaticProvider(
        _assessment(
            "supported",
            supporting=(first.evidence_id,),
            contradicting=(second.evidence_id,),
        )
    )

    result = asyncio.run(verify_answer_claims(answer, bundle, verifier=verifier))

    assert result.answer.status == "abstained"
    assert result.claim_results[0].conflict_detected
    assert result.conflicting_claims == answer.claims
