"""Composed offline tests for the production retrieval-to-verification pipeline.

These tests prove the wiring and safety boundaries using synthetic fixture text.
They do not validate live AU Bank content, embedding quality, or real model quality.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.evidence.engine import build_evidence_bundle
import app.evidence.engine as evidence_engine
import app.retrieval.hybrid_engine as hybrid_engine
from app.llm.provider import GenerationRequest, GenerationResult
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument
from app.retrieval.embeddings import MODEL_ID
from app.retrieval.hybrid_engine import search_chunks_hybrid
from app.evidence.source_metadata import load_source_metadata
from app.schemas.answer import AnswerRequest
from app.services.chat import ChatService
from app.main import create_app


FIXTURE_URL = "https://fixture.invalid/synthetic-document-001"
FIXTURE_TEXT = "SYNTHETIC TEST FIXTURE ONLY. The sample service is available."
FIXTURE_STAMP = datetime(2026, 1, 2, tzinfo=UTC)
SUPPORTED_CLAIM = "The sample service is available."
UNSUPPORTED_CLAIM = "The sample service is unavailable."


class DeterministicQueryEmbedder:
    """Small deterministic query vector; no model is loaded or downloaded."""

    model_id = MODEL_ID
    dimension = 384

    def embed_query(self, query: str) -> list[float] | None:
        if "sample service" not in query.lower():
            return None
        return [1.0, *([0.0] * (self.dimension - 1))]


class DeterministicProvider:
    """Fake only the external inference boundary; production parsing/verification runs."""

    def __init__(self, *, claim_text: str = SUPPORTED_CLAIM) -> None:
        self.claim_text = claim_text
        self.calls = 0

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.calls += 1
        payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
        if self.calls == 1:
            evidence_id = payload["evidence"][0]["evidence_id"]
            response = {
                "status": "answered",
                "language": "english",
                "abstention_reason": None,
                "claims": [{
                    "claim_id": "fixture-claim",
                    "text": self.claim_text,
                    "evidence_ids": [evidence_id],
                }],
            }
        else:
            supported = self.claim_text == SUPPORTED_CLAIM
            response = {"assessments": []}
            for claim in payload["claims"]:
                evidence_id = claim["cited_evidence_ids"][0]
                sentence_index = next(
                    candidate["sentence_index"]
                    for item in payload["evidence"]
                    if item["evidence_id"] == evidence_id
                    for candidate in item["sentence_candidates"]
                )
                response["assessments"].append({
                    "claim_id": claim["claim_id"],
                    "status": "supported" if supported else "insufficient",
                    "explanation": "Deterministic synthetic test assessment.",
                    "supporting_evidence_ids": [evidence_id] if supported else [],
                    "contradicting_evidence_ids": [],
                    "supporting_quotes": ([{
                        "evidence_id": evidence_id,
                        "sentence_index": sentence_index,
                    }] if supported else []),
                })
        return GenerationResult(text=json.dumps(response), model="synthetic-test-provider")


def _seed_fixture(engine) -> None:
    init_db(engine)
    session_factory = create_session_factory(engine)
    content_hash = hashlib.sha256(FIXTURE_TEXT.encode("utf-8")).hexdigest()
    vector = json.dumps([1.0, *([0.0] * 383)])
    with session_factory.begin() as session:
        session.add(CrawlUrlState(
            normalized_url=FIXTURE_URL,
            original_url=FIXTURE_URL,
            category="html",
            sitemap_source="synthetic-test-fixture",
            status="success",
            final_url=FIXTURE_URL,
            canonical_url=FIXTURE_URL,
            content_sha256=content_hash,
            fetched_at=FIXTURE_STAMP,
        ))
        document = CrawledDocument(
            normalized_url=FIXTURE_URL,
            source_url=FIXTURE_URL,
            final_url=FIXTURE_URL,
            canonical_url=FIXTURE_URL,
            category="html",
            content_type="text/plain",
            title="Synthetic test fixture (not AU Bank content)",
            extracted_text=FIXTURE_TEXT,
            extractor_used="synthetic-test-fixture",
            word_count=len(FIXTURE_TEXT.split()),
            content_sha256=content_hash,
            fetched_at=FIXTURE_STAMP,
        )
        session.add(document)
        session.flush()
        session.add(DocumentChunk(
            document_id=document.id,
            chunk_index=0,
            chunk_hash=content_hash,
            text=FIXTURE_TEXT,
            token_count=len(FIXTURE_TEXT.split()),
            char_count=len(FIXTURE_TEXT),
            source_url=FIXTURE_URL,
            canonical_url=FIXTURE_URL,
            title="Synthetic test fixture (not AU Bank content)",
            category="html",
            section_heading="Synthetic fixture statement",
            content_sha256=content_hash,
            fetched_at=FIXTURE_STAMP,
            embedding_model=MODEL_ID,
            embedding_dim=384,
            embedding_json=vector,
        ))


@pytest.fixture
def composed_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build production components around one explicitly temporary DB file."""
    db_path = tmp_path / "dhara-synthetic-e2e.sqlite3"
    engine = create_sqlite_engine(db_path)
    _seed_fixture(engine)
    database = DatabaseRuntime(
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    settings = Settings(_env_file=None, crawler_allowed_hosts=("fixture.invalid",))
    # The allowlist is test configuration only; production URL/provenance checks stay on.
    monkeypatch.setattr(evidence_engine, "get_settings", lambda: settings)
    monkeypatch.setattr(hybrid_engine, "get_settings", lambda: settings)
    embedder = DeterministicQueryEmbedder()

    def retrieve(query: str, *, top_k: int, database: DatabaseRuntime):
        return search_chunks_hybrid(
            query, top_k=top_k, database=database, embedder=embedder
        )

    def build_fixture_evidence(results, *, source_metadata):
        return build_evidence_bundle(
            results,
            source_metadata=source_metadata,
            allowed_hosts=settings.crawler_allowed_hosts,
        )

    provider = DeterministicProvider(claim_text=SUPPORTED_CLAIM)
    service = ChatService(
        provider_factory=lambda: provider,
        database=database,
        retriever=retrieve,
        metadata_loader=load_source_metadata,
        evidence_builder=build_fixture_evidence,
    )
    yield service, db_path, provider
    engine.dispose()


def test_supported_question_runs_actual_hybrid_evidence_generation_and_verification(
    composed_service,
) -> None:
    service, _db_path, provider = composed_service
    response = asyncio.run(service.handle_chat(AnswerRequest(
        query="Is the sample service available?",
        requested_language="english",
    )))

    assert response.verification.status == "verified"
    assert response.verification.answer.answer == SUPPORTED_CLAIM
    assert response.verification.answer.claims[0].support_status == "supported"
    assert response.verification.answer.claims[0].evidence_ids
    assert response.verification.answer.claims[0].citation_ids
    assert response.evidence.status == "prepared"
    assert response.evidence.evidence[0].citation.url == FIXTURE_URL
    assert response.evidence.evidence[0].bm25_rank == 1
    assert response.evidence.evidence[0].vector_rank == 1
    assert provider.calls == 2  # answer generation, then claim verification


def test_unrelated_question_abstains_without_calling_inference(composed_service) -> None:
    service, _db_path, provider = composed_service
    response = asyncio.run(service.handle_chat(AnswerRequest(
        query="Which unrelated orbital telescope observed a distant galaxy?",
        requested_language="english",
    )))

    assert response.verification.status == "abstained"
    assert response.verification.answer.status == "abstained"
    assert response.verification.answer.abstention_reason == "no_supported_claims"
    assert not response.verification.answer.claims
    assert not response.evidence.evidence
    assert provider.calls == 0


def test_unsupported_generated_claim_is_removed_and_system_abstains(
    composed_service,
) -> None:
    service, _db_path, _provider = composed_service
    # Replace only the deterministic fixture provider's generated claim.
    service._provider_factory = lambda: DeterministicProvider(
        claim_text=UNSUPPORTED_CLAIM
    )
    response = asyncio.run(service.handle_chat(AnswerRequest(
        query="Is the sample service available?",
        requested_language="english",
    )))

    assert response.verification.status == "abstained"
    assert response.verification.answer.status == "abstained"
    assert response.verification.answer.abstention_reason == "no_supported_claims"
    assert not response.verification.answer.claims
    assert UNSUPPORTED_CLAIM not in response.verification.answer.answer
    assert response.verification.unresolved_claims[0].text == UNSUPPORTED_CLAIM


def test_fastapi_chat_route_uses_isolated_service_and_serializes_real_response(
    composed_service,
) -> None:
    service, db_path, _provider = composed_service
    app = create_app(settings=Settings(_env_file=None, database_url=None), chat_service=service)
    with TestClient(app) as client:
        response = client.post("/api/v1/chat", json={
            "query": "Is the sample service available?",
            "requested_language": "english",
            "max_output_tokens": 64,
        })

    assert response.status_code == 200
    body = response.json()
    assert body["verification"]["status"] == "verified"
    assert body["verification"]["answer"]["answer"] == SUPPORTED_CLAIM
    assert body["verification"]["answer"]["claims"][0]["evidence_ids"]
    assert body["verification"]["answer"]["citations"][0]["url"] == FIXTURE_URL
    assert body["evidence"]["status"] == "prepared"
    assert db_path.name == "dhara-synthetic-e2e.sqlite3"
