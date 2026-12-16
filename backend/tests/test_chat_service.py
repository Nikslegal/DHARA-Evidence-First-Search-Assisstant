"""Offline tests for request-level chat orchestration."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from app.evidence.engine import build_evidence_bundle
from app.generation import AnswerProviderError
from app.llm import GenerationRequest, GenerationResult
from app.schemas.answer import AnswerRequest
from app.schemas.retrieval import HybridRetrievedChunk
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import (
    create_db_engine,
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.services.chat import ChatOrchestrationError, ChatService
from app.services.conversation import ConversationService


STAMP = datetime(2025, 1, 2, tzinfo=UTC)


def _chunk(
    *,
    chunk_id: int = 41,
    text: str = "Synthetic evidence states that the sample service is available.",
    source_url: str = "https://au.bank.in/fixture",
) -> HybridRetrievedChunk:
    return HybridRetrievedChunk(
        chunk_id=chunk_id,
        document_id=17,
        chunk_index=0,
        text=text,
        source_url=source_url,
        canonical_url=source_url,
        title="Synthetic fixture",
        category="fixture",
        section_heading="Synthetic section",
        page_number=None,
        content_sha256="a" * 64,
        fetched_at=STAMP,
        bm25_rank=1,
        vector_rank=1,
        bm25_score=-0.7,
        vector_score=0.91,
        rrf_score=1 / 61 + 1 / 61,
    )


class FakeProvider:
    def __init__(self, *, fail_on_call: int | None = None, two_claims: bool = False):
        self.calls = 0
        self.closed = False
        self.fail_on_call = fail_on_call
        self.two_claims = two_claims

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise RuntimeError("synthetic provider failure")
        user_payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
        if self.calls == 1:
            evidence_id = user_payload["evidence"][0]["evidence_id"]
            claims = [{
                "claim_id": "c1",
                "text": "The sample service is available.",
                "evidence_ids": [evidence_id],
            }]
            if self.two_claims:
                claims.append({
                    "claim_id": "c2",
                    "text": "A second sample statement is present.",
                    "evidence_ids": [evidence_id],
                })
            output = {
                "status": "answered",
                "language": "english",
                "abstention_reason": None,
                "claims": claims,
            }
        else:
            claim_id = user_payload["claim"]["claim_id"]
            evidence_id = next(
                item["evidence_id"]
                for item in user_payload["evidence"]
                if item["cited_for_claim"]
            )
            supported = claim_id == "c1"
            output = {
                "status": "supported" if supported else "insufficient",
                "explanation": "Synthetic assessment.",
                "supporting_evidence_ids": [evidence_id] if supported else [],
                "contradicting_evidence_ids": [],
                "supporting_quotes": [],
            }
        return GenerationResult(text=json.dumps(output), model="fake")

    async def aclose(self) -> None:
        self.closed = True


class ProviderFactory:
    def __init__(self, **provider_kwargs):
        self.provider_kwargs = provider_kwargs
        self.provider: FakeProvider | None = None

    def __call__(self) -> FakeProvider:
        self.provider = FakeProvider(**self.provider_kwargs)
        return self.provider


def _service(
    *,
    conversation_database: DatabaseRuntime,
    chunks: list[HybridRetrievedChunk] | None = None,
    provider_factory: ProviderFactory | None = None,
    retriever=None,
    metadata_loader=None,
    evidence_builder=build_evidence_bundle,
    answer_generator=None,
    answer_verifier=None,
    database=None,
) -> ChatService:
    returned_chunks = [_chunk()] if chunks is None else chunks

    def retrieve(_query: str, **_kwargs):
        return returned_chunks

    def load_metadata(_document_ids, **_kwargs):
        return {}

    kwargs = {
        "provider_factory": provider_factory or ProviderFactory(),
        "database": database or SimpleNamespace(dialect="sqlite"),
        "retriever": retriever or retrieve,
        "metadata_loader": metadata_loader or load_metadata,
        "evidence_builder": evidence_builder,
        "conversation_service": ConversationService(conversation_database),
    }
    if answer_generator is not None:
        kwargs["answer_generator"] = answer_generator
    if answer_verifier is not None:
        kwargs["answer_verifier"] = answer_verifier
    return ChatService(**kwargs)


@pytest.fixture
def conversation_database(tmp_path: Path) -> Iterator[DatabaseRuntime]:
    engine = create_sqlite_engine(tmp_path / "chat-service.sqlite3")
    init_db(engine)
    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        yield database
    finally:
        engine.dispose()


def test_successful_orchestration_returns_verified_answer_and_provenance(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory()
    result = asyncio.run(
        _service(
            conversation_database=conversation_database,
            provider_factory=factory,
        ).handle_chat(
            AnswerRequest(query="What does the synthetic fixture say?")
        )
    )

    assert result.verification.status == "verified"
    assert result.verification.answer.status == "answered"
    assert result.verification.answer.answer == "The sample service is available."
    assert result.verification.answer.claims[0].support_status == "supported"
    assert result.verification.answer.citations == result.evidence.citations
    assert result.evidence.evidence[0].chunk_id == 41
    assert result.evidence.evidence[0].text == _chunk().text
    assert factory.provider is not None and factory.provider.calls == 2
    assert factory.provider.closed


def test_empty_retrieval_abstains_without_provider_calls(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory()
    result = asyncio.run(
        _service(
            conversation_database=conversation_database,
            chunks=[],
            provider_factory=factory,
        ).handle_chat(
            AnswerRequest(query="Unmatched synthetic question")
        )
    )
    assert result.evidence.status == "no_retrieval_results"
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.claims == ()
    assert factory.provider is not None and factory.provider.calls == 0


def test_invalid_provenance_abstains_without_provider_calls(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory()
    result = asyncio.run(
        _service(
            conversation_database=conversation_database,
            chunks=[_chunk(source_url="https://outside.invalid/fixture")],
            provider_factory=factory,
        ).handle_chat(AnswerRequest(query="What does this fixture say?"))
    )
    assert result.evidence.status == "no_citable_evidence"
    assert result.evidence.abstention_reason == "invalid_provenance"
    assert result.verification.answer.status == "abstained"
    assert factory.provider is not None and factory.provider.calls == 0


def test_generation_failure_propagates_and_closes_provider(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory(fail_on_call=1)
    with pytest.raises(AnswerProviderError, match="provider failed"):
        asyncio.run(
            _service(
                conversation_database=conversation_database,
                provider_factory=factory,
            ).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )
    assert factory.provider is not None and factory.provider.closed


def test_provider_configuration_failure_is_reported_as_safe_generation_error(
    conversation_database: DatabaseRuntime,
) -> None:
    def unavailable_provider():
        raise ValueError("private local endpoint configuration")

    service = _service(
        conversation_database=conversation_database,
        provider_factory=unavailable_provider,
    )
    with pytest.raises(AnswerProviderError, match="provider is unavailable"):
        asyncio.run(service.handle_chat(AnswerRequest(query="Synthetic question")))


def test_verification_provider_failure_returns_fail_closed_abstention(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory(fail_on_call=2)
    result = asyncio.run(
        _service(
            conversation_database=conversation_database,
            provider_factory=factory,
        ).handle_chat(
            AnswerRequest(query="Synthetic question")
        )
    )
    assert result.verification.status == "verification_failed"
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.claims == ()
    assert factory.provider is not None and factory.provider.closed


def test_partial_verification_exposes_only_supported_claim_as_final_answer(
    conversation_database: DatabaseRuntime,
) -> None:
    factory = ProviderFactory(two_claims=True)
    result = asyncio.run(
        _service(
            conversation_database=conversation_database,
            provider_factory=factory,
        ).handle_chat(
            AnswerRequest(query="Synthetic question")
        )
    )
    assert result.verification.status == "partial"
    assert result.verification.answer.answer == "The sample service is available."
    assert [claim.claim_id for claim in result.verification.answer.claims] == ["c1"]
    assert [claim.claim_id for claim in result.verification.unresolved_claims] == ["c2"]


def test_retrieval_and_metadata_receive_the_same_database_dependency(
    conversation_database: DatabaseRuntime,
) -> None:
    calls: list[tuple[str, object]] = []
    database = SimpleNamespace(dialect="sqlite")

    def retrieve(_query, *, top_k, database):
        calls.append(("retrieve", database))
        assert top_k == 5
        return [_chunk()]

    def metadata(document_ids, *, database):
        calls.append(("metadata", database))
        assert document_ids == (17,)
        return {}

    asyncio.run(
        _service(
            conversation_database=conversation_database,
            retriever=retrieve,
            metadata_loader=metadata,
            database=database,
        ).handle_chat(AnswerRequest(query="Synthetic question"))
    )
    assert calls == [
        ("retrieve", database),
        ("metadata", database),
    ]


def test_synchronous_retrieval_runs_outside_the_async_event_loop(
    conversation_database: DatabaseRuntime,
) -> None:
    started = threading.Event()
    release = threading.Event()

    def blocking_retriever(_query, **_kwargs):
        started.set()
        assert release.wait(timeout=2)
        return []

    async def run() -> None:
        task = asyncio.create_task(
            _service(
                conversation_database=conversation_database,
                retriever=blocking_retriever,
            ).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )
        assert await asyncio.to_thread(started.wait, 1)
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        await task

    asyncio.run(run())


def test_verifier_contract_violation_is_rejected(
    conversation_database: DatabaseRuntime,
) -> None:
    async def invalid_verifier(*_args, **_kwargs):
        return object()

    with pytest.raises(ChatOrchestrationError, match="invalid result type"):
        asyncio.run(
            _service(
                conversation_database=conversation_database,
                answer_verifier=invalid_verifier,
            ).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )


def test_no_raw_unverified_answer_is_returned(
    conversation_database: DatabaseRuntime,
) -> None:
    result = asyncio.run(
        _service(conversation_database=conversation_database).handle_chat(
            AnswerRequest(query="Synthetic question")
        )
    )
    assert result.verification.answer.status == "answered"
    assert result.verification.answer.claims[0].support_status == "supported"
    assert not hasattr(result, "answer")


def test_postgresql_database_never_falls_back_to_sqlite_retrieval(
    conversation_database: DatabaseRuntime,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://dhara:unused@example.invalid:5432/dhara"
    )
    database = DatabaseRuntime(engine, create_session_factory(engine))
    factory = ProviderFactory()
    calls: list[tuple[str, object]] = []

    def retrieve(_query, *, top_k, database):
        calls.append(("retrieve", database))
        assert top_k == 5
        return [_chunk()]

    def metadata(document_ids, *, database):
        calls.append(("metadata", database))
        assert document_ids == (17,)
        return {}

    try:
        result = asyncio.run(
            _service(
                conversation_database=conversation_database,
                provider_factory=factory,
                retriever=retrieve,
                metadata_loader=metadata,
                database=database,
            ).handle_chat(AnswerRequest(query="Synthetic question"))
        )
        assert result.verification.status == "verified"
        assert factory.provider is not None and factory.provider.closed
        assert calls == [
            ("retrieve", database),
            ("metadata", database),
        ]
        assert calls[0][1] is database
        assert calls[1][1] is database
    finally:
        engine.dispose()


def test_missing_database_fails_before_retrieval_or_answer_generation() -> None:
    retrieval_called = False

    def retrieve(*_args, **_kwargs):
        nonlocal retrieval_called
        retrieval_called = True
        return []

    service = ChatService(retriever=retrieve)
    with pytest.raises(DatabaseUnavailableError, match="explicitly configured database"):
        asyncio.run(service.handle_chat(AnswerRequest(query="Synthetic question")))
    assert retrieval_called is False
