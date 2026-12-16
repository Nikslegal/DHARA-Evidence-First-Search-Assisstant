"""Offline end-to-end coverage for persistent, contextualized chat turns."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import threading
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.database.runtime import DatabaseRuntime
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.evidence import engine as evidence_engine
from app.llm.provider import GenerationRequest, GenerationResult
from app.models.conversations import Conversation, ConversationMessage
from app.retrieval.hybrid_engine import HybridRetrievedChunk
from app.schemas.answer import AnswerRequest
from app.services.chat import ChatService
from app.services.conversation import ConversationService
from app.main import create_app


STAMP = datetime(2026, 12, 16, tzinfo=UTC)
SOURCE_URL = "https://au.bank.in/synthetic-conversation-fixture"
FINAL_TEXT = "The retrieved fixture supports this synthetic statement."


def _chunk(index: int) -> HybridRetrievedChunk:
    content = f"Fresh fixture evidence {index} supports the synthetic statement."
    return HybridRetrievedChunk(
        chunk_id=100 + index,
        document_id=20,
        chunk_index=0,
        text=content,
        source_url=SOURCE_URL,
        canonical_url=SOURCE_URL,
        title="Synthetic conversation fixture",
        category="fixture",
        section_heading="Synthetic evidence",
        page_number=None,
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
        fetched_at=STAMP,
        bm25_rank=1,
        vector_rank=1,
        bm25_score=-0.5,
        vector_score=0.9,
        rrf_score=2 / 61,
    )


class DeterministicProvider:
    def __init__(
        self,
        *,
        observations: list[dict[str, object]],
        fail_generation: bool = False,
        abstain: bool = False,
        reject_claim: bool = False,
    ) -> None:
        self.observations = observations
        self.fail_generation = fail_generation
        self.abstain = abstain
        self.reject_claim = reject_claim

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
        if "claim" not in payload:
            self.observations.append(payload)
            if self.fail_generation:
                raise RuntimeError("synthetic generation failure")
            if self.abstain:
                result = {
                    "status": "abstained",
                    "language": _resolved_language(payload["requested_language"]),
                    "abstention_reason": "insufficient_evidence",
                    "claims": [],
                }
            else:
                result = {
                    "status": "answered",
                    "language": _resolved_language(payload["requested_language"]),
                    "abstention_reason": None,
                    "claims": [{
                        "claim_id": "synthetic-claim",
                        "text": FINAL_TEXT,
                        "evidence_ids": [payload["evidence"][0]["evidence_id"]],
                    }],
                }
        else:
            evidence_id = next(
                item["evidence_id"]
                for item in payload["evidence"]
                if item["cited_for_claim"]
            )
            result = {
                "status": "contradicted" if self.reject_claim else "supported",
                "explanation": "Synthetic deterministic fixture assessment.",
                "supporting_evidence_ids": (
                    [] if self.reject_claim else [evidence_id]
                ),
                "contradicting_evidence_ids": (
                    [evidence_id] if self.reject_claim else []
                ),
                "supporting_quotes": [],
            }
        return GenerationResult(text=json.dumps(result), model="synthetic-test")

    async def aclose(self) -> None:
        return None


def _resolved_language(requested: str) -> str:
    return requested if requested in {"english", "hindi", "hinglish"} else "english"


class Harness:
    def __init__(
        self,
        engine,
        database: DatabaseRuntime,
        client: TestClient,
        retrieval_queries: list[str],
        generation_payloads: list[dict[str, object]],
        retrieval_started: threading.Event,
        release_retrieval: threading.Event,
    ) -> None:
        self.engine = engine
        self.database = database
        self.client = client
        self.retrieval_queries = retrieval_queries
        self.generation_payloads = generation_payloads
        self.retrieval_started = retrieval_started
        self.release_retrieval = release_retrieval

    def messages(self, conversation_id: UUID) -> list[ConversationMessage]:
        with self.database.session() as session:
            return list(
                session.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == conversation_id)
                    .order_by(ConversationMessage.sequence)
                ).all()
            )


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = create_sqlite_engine(tmp_path / "multi-turn.sqlite3")
    init_db(engine)
    database = DatabaseRuntime(engine, create_session_factory(engine))
    settings = Settings(
        _env_file=None,
        database_url=None,
        crawler_allowed_hosts=("au.bank.in",),
    )
    monkeypatch.setattr(evidence_engine, "get_settings", lambda: settings)

    retrieval_queries: list[str] = []
    generation_payloads: list[dict[str, object]] = []
    response_mode = {
        "fail_generation": False,
        "abstain": False,
        "reject_claim": False,
        "block_retrieval": False,
    }
    retrieval_started = threading.Event()
    release_retrieval = threading.Event()

    def retrieve(query: str, *, top_k: int, database: DatabaseRuntime):
        assert top_k == 5
        retrieval_queries.append(query)
        if response_mode["block_retrieval"]:
            retrieval_started.set()
            if not release_retrieval.wait(timeout=5):
                raise RuntimeError("synthetic retrieval gate timed out")
        return [_chunk(len(retrieval_queries))]

    def provider_factory() -> DeterministicProvider:
        return DeterministicProvider(
            observations=generation_payloads,
            fail_generation=response_mode["fail_generation"],
            abstain=response_mode["abstain"],
            reject_claim=response_mode["reject_claim"],
        )

    service = ChatService(
        database=database,
        provider_factory=provider_factory,
        retriever=retrieve,
        metadata_loader=lambda _ids, **_kwargs: {},
    )
    with TestClient(create_app(settings=settings, chat_service=service)) as client:
        yield Harness(
            engine,
            database,
            client,
            retrieval_queries,
            generation_payloads,
            retrieval_started,
            release_retrieval,
        ), response_mode
    engine.dispose()


def test_new_request_returns_server_created_conversation_id(harness) -> None:
    state, _mode = harness
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about AU Bank savings accounts."},
    )

    assert response.status_code == 200
    conversation_id = UUID(response.json()["conversation_id"])
    messages = state.messages(conversation_id)
    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[0].content == "Tell me about AU Bank savings accounts."
    assert messages[1].content == FINAL_TEXT


def test_followup_reuses_id_contextualizes_query_and_retrieves_fresh_evidence(
    harness,
) -> None:
    state, _mode = harness
    first = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about AU Bank savings accounts."},
    )
    conversation_id = first.json()["conversation_id"]
    first_chunk_id = first.json()["evidence"]["evidence"][0]["chunk_id"]

    second = state.client.post(
        "/api/v1/chat",
        json={
            "query": "What is its minimum balance?",
            "conversation_id": conversation_id,
        },
    )

    assert second.status_code == 200
    assert second.json()["conversation_id"] == conversation_id
    assert len(state.retrieval_queries) == 2
    assert "Tell me about AU Bank savings accounts." in state.retrieval_queries[1]
    assert "What is its minimum balance?" in state.retrieval_queries[1]
    assert FINAL_TEXT not in state.retrieval_queries[1]
    assert "Tell me about AU Bank savings accounts." in str(
        state.generation_payloads[-1]["question_context"]
    )
    assert second.json()["evidence"]["evidence"][0]["chunk_id"] != first_chunk_id
    assert (
        second.json()["verification"]["answer"]["citations"][0]["content_sha256"]
        != first.json()["verification"]["answer"]["citations"][0]["content_sha256"]
    )


def test_conversation_context_is_isolated_between_ids(harness) -> None:
    state, _mode = harness
    first = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about savings accounts."},
    )
    second = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about loan interest."},
    )
    first_id = first.json()["conversation_id"]
    second_id = second.json()["conversation_id"]

    followup = state.client.post(
        "/api/v1/chat",
        json={"query": "What is its rate?", "conversation_id": second_id},
    )

    assert first_id != second_id
    assert followup.status_code == 200
    assert "Tell me about loan interest." in state.retrieval_queries[-1]
    assert "Tell me about savings accounts." not in state.retrieval_queries[-1]


@pytest.mark.parametrize(
    ("conversation_id", "expected_status"),
    [
        ("not-a-uuid", 422),
        (str(uuid4()), 404),
    ],
)
def test_malformed_and_unknown_conversation_ids_are_rejected(
    harness, conversation_id: str, expected_status: int
) -> None:
    state, _mode = harness
    response = state.client.post(
        "/api/v1/chat",
        json={
            "query": "What does it cost?",
            "conversation_id": conversation_id,
        },
    )

    assert response.status_code == expected_status
    if expected_status == 404:
        assert response.json() == {"detail": "The conversation is not available."}
    assert state.retrieval_queries == []


def test_expired_conversation_id_returns_safe_not_found(harness) -> None:
    state, _mode = harness
    created = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about savings accounts."},
    )
    conversation_id = UUID(created.json()["conversation_id"])
    with state.database.transaction() as session:
        conversation = session.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.expires_at = datetime(2000, 1, 1, tzinfo=UTC)

    expired = state.client.post(
        "/api/v1/chat",
        json={
            "query": "What is its minimum balance?",
            "conversation_id": str(conversation_id),
        },
    )

    assert expired.status_code == 404
    assert expired.json() == {"detail": "The conversation is not available."}


def test_old_client_without_conversation_id_remains_compatible(harness) -> None:
    state, _mode = harness
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "Is the synthetic fixture available?"},
    )

    assert response.status_code == 200
    assert UUID(response.json()["conversation_id"])
    assert response.json()["verification"]["status"] == "verified"


def test_client_message_id_makes_retries_idempotent(harness) -> None:
    state, _mode = harness
    message_id = str(uuid4())
    payload = {
        "query": "Is the synthetic fixture available?",
        "client_message_id": message_id,
    }

    first = state.client.post("/api/v1/chat", json=payload)
    conversation_id = first.json()["conversation_id"]
    retry_payload = {**payload, "conversation_id": conversation_id}
    retry = state.client.post("/api/v1/chat", json=retry_payload)
    conflicting = state.client.post(
        "/api/v1/chat",
        json={**retry_payload, "query": "A different question."},
    )

    assert first.status_code == retry.status_code == 200
    assert first.json()["conversation_id"] == conversation_id
    assert retry.json()["conversation_id"] == conversation_id
    assert retry.json() == first.json()
    assert len(state.retrieval_queries) == 1
    assert len(state.generation_payloads) == 1
    assert conflicting.status_code == 409
    assert conflicting.json() == {"detail": "The message could not be accepted."}
    assert len(state.retrieval_queries) == 1
    assert len(state.generation_payloads) == 1
    messages = state.messages(UUID(conversation_id))
    assert [message.role for message in messages] == ["user", "assistant"]


def test_legacy_completed_request_returns_conflict_without_pipeline_calls(
    harness,
) -> None:
    state, _mode = harness
    created = state.client.post(
        "/api/v1/chat",
        json={"query": "Create a conversation for a legacy request."},
    )
    conversation_id = UUID(created.json()["conversation_id"])
    query = "Legacy completed question."
    client_message_id = uuid4()
    conversations = ConversationService(state.database)
    user_message = conversations.append_user_message(
        conversation_id,
        query,
        client_message_id=client_message_id,
    )
    conversations.append_final_response(
        conversation_id,
        user_message.message_id,
        "Legacy stored answer without replay metadata.",
    )
    state.retrieval_queries.clear()
    state.generation_payloads.clear()

    retry = state.client.post(
        "/api/v1/chat",
        json={
            "query": query,
            "conversation_id": str(conversation_id),
            "client_message_id": str(client_message_id),
        },
    )

    assert retry.status_code == 409
    assert retry.json() == {"detail": "The message could not be accepted."}
    assert state.retrieval_queries == []
    assert state.generation_payloads == []


def test_snapshot_excludes_verifier_diagnostics_and_replays_public_response(
    harness,
) -> None:
    state, mode = harness
    mode["reject_claim"] = True
    client_message_id = str(uuid4())
    payload = {
        "query": "Is the synthetic fixture available?",
        "client_message_id": client_message_id,
    }

    original = state.client.post("/api/v1/chat", json=payload)
    conversation_id = UUID(original.json()["conversation_id"])
    user_message = state.messages(conversation_id)[0]
    snapshot = user_message.response_snapshot
    assert snapshot is not None

    assert set(snapshot) == {"verification", "evidence", "conversation_id"}
    assert set(snapshot["verification"]) == {
        "status",
        "answer",
        "accepted_claims",
    }
    assert FINAL_TEXT not in json.dumps(snapshot)
    assert "Synthetic deterministic fixture assessment." not in json.dumps(snapshot)
    assert original.json()["verification"]["status"] == "abstained"
    assert original.json()["verification"]["rejected_claims"] == []

    replay = state.client.post(
        "/api/v1/chat",
        json={**payload, "conversation_id": str(conversation_id)},
    )

    assert replay.status_code == 200
    assert replay.json() == original.json()
    assert len(state.retrieval_queries) == 1
    assert len(state.generation_payloads) == 1


def test_concurrent_duplicate_is_rejected_while_original_is_processing(
    harness,
) -> None:
    state, mode = harness
    created = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about synthetic savings accounts."},
    )
    conversation_id = created.json()["conversation_id"]
    state.retrieval_queries.clear()
    state.generation_payloads.clear()
    state.retrieval_started.clear()
    state.release_retrieval.clear()
    mode["block_retrieval"] = True
    message_id = str(uuid4())
    payload = {
        "query": "What is its minimum balance?",
        "conversation_id": conversation_id,
        "client_message_id": message_id,
    }

    with ThreadPoolExecutor(max_workers=1) as executor:
        original = executor.submit(state.client.post, "/api/v1/chat", json=payload)
        try:
            assert state.retrieval_started.wait(timeout=3)
            duplicate = state.client.post("/api/v1/chat", json=payload)
        finally:
            state.release_retrieval.set()
            mode["block_retrieval"] = False
        original_response = original.result(timeout=10)

    assert original_response.status_code == 200
    assert duplicate.status_code == 409
    assert len(state.retrieval_queries) == 1
    assert len(state.generation_payloads) == 1


def test_failed_idempotent_request_can_be_retried(harness) -> None:
    state, mode = harness
    created = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about synthetic savings accounts."},
    )
    conversation_id = created.json()["conversation_id"]
    query = "What is its minimum balance?"
    message_id = str(uuid4())
    payload = {
        "query": query,
        "conversation_id": conversation_id,
        "client_message_id": message_id,
    }
    mode["fail_generation"] = True
    failed = state.client.post("/api/v1/chat", json=payload)
    messages_after_failure = state.messages(UUID(conversation_id))
    mode["fail_generation"] = False
    retried = state.client.post("/api/v1/chat", json=payload)

    messages = state.messages(UUID(conversation_id))
    assert failed.status_code == 503
    assert sum(
        message.role == "user" and message.content == query
        for message in messages_after_failure
    ) == 1
    assert sum(message.role == "assistant" for message in messages_after_failure) == 1
    assert retried.status_code == 200
    assert sum(message.role == "user" and message.content == query for message in messages) == 1
    assert sum(message.role == "assistant" for message in messages) == 2
    assert len(state.retrieval_queries) == 3


def test_unresolved_followup_requests_clarification_after_fresh_retrieval(
    harness,
) -> None:
    state, _mode = harness
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "How do I open it?"},
    )

    assert response.status_code == 200
    assert response.json()["verification"]["status"] == "abstained"
    assert response.json()["verification"]["answer"]["claims"] == []
    assert "which product or service" in response.json()["verification"]["answer"][
        "answer"
    ].lower()
    assert state.retrieval_queries == ["How do I open it?"]
    conversation_id = UUID(response.json()["conversation_id"])
    messages = state.messages(conversation_id)
    assert [message.role for message in messages] == ["user", "assistant"]


def test_omitted_language_inherits_preference_and_explicit_auto_resets_it(
    harness,
) -> None:
    state, _mode = harness
    first = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Tell me about savings accounts.",
            "requested_language": "hindi",
        },
    )
    conversation_id = first.json()["conversation_id"]
    second = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Tell me more.",
            "conversation_id": conversation_id,
        },
    )
    third = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Another question.",
            "conversation_id": conversation_id,
            "requested_language": "auto",
        },
    )
    fourth = state.client.post(
        "/api/v1/chat",
        json={
            "query": "One more question.",
            "conversation_id": conversation_id,
        },
    )

    assert second.status_code == third.status_code == fourth.status_code == 200
    assert state.generation_payloads[-3]["requested_language"] == "hindi"
    assert state.generation_payloads[-2]["requested_language"] == "auto"
    assert state.generation_payloads[-1]["requested_language"] == "auto"


def test_explicit_english_overrides_saved_language_preference(harness) -> None:
    state, _mode = harness
    first = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Tell me about savings accounts.",
            "requested_language": "hindi",
        },
    )
    conversation_id = first.json()["conversation_id"]
    override = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Tell me more.",
            "conversation_id": conversation_id,
            "requested_language": "english",
        },
    )
    omitted = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Another question.",
            "conversation_id": conversation_id,
        },
    )

    assert override.status_code == omitted.status_code == 200
    assert state.generation_payloads[-2]["requested_language"] == "english"
    assert state.generation_payloads[-1]["requested_language"] == "english"


def test_ambiguous_followup_after_two_subjects_requests_clarification(
    harness,
) -> None:
    state, _mode = harness
    first = state.client.post(
        "/api/v1/chat",
        json={"query": "Tell me about savings accounts."},
    )
    conversation_id = first.json()["conversation_id"]
    second = state.client.post(
        "/api/v1/chat",
        json={
            "query": "Tell me about personal loans.",
            "conversation_id": conversation_id,
        },
    )
    generation_count = len(state.generation_payloads)
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "What about it?", "conversation_id": conversation_id},
    )

    assert second.status_code == response.status_code == 200
    assert response.json()["verification"]["status"] == "abstained"
    assert response.json()["verification"]["answer"]["claims"] == []
    assert "which product or service" in response.json()["verification"]["answer"][
        "answer"
    ].lower()
    assert len(state.generation_payloads) == generation_count
    assert state.retrieval_queries[-1] == "What about it?"


def test_abstention_persists_only_the_safe_final_response(harness) -> None:
    state, mode = harness
    mode["abstain"] = True
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "Question with insufficient fixture evidence."},
    )
    conversation_id = UUID(response.json()["conversation_id"])
    messages = state.messages(conversation_id)

    assert response.status_code == 200
    assert response.json()["verification"]["status"] == "abstained"
    assert response.json()["verification"]["answer"]["claims"] == []
    assert [message.role for message in messages] == ["user", "assistant"]
    assert (
        messages[1].content
        == "I could not verify any answer claim from the supplied evidence."
    )
    assert (
        messages[1].content
        == response.json()["verification"]["answer"]["answer"]
    )
    assert FINAL_TEXT not in messages[1].content


def test_generation_failure_does_not_persist_assistant_draft(harness) -> None:
    state, mode = harness
    mode["fail_generation"] = True
    response = state.client.post(
        "/api/v1/chat",
        json={"query": "Question where the provider fails."},
    )
    with state.database.session() as session:
        conversations = session.scalars(select(ConversationMessage)).all()

    assert response.status_code == 503
    assert [message.role for message in conversations] == ["user"]
    assert FINAL_TEXT not in response.text
