"""Request-scoped orchestration for evidence-first chat."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from uuid import UUID

from app.evidence.engine import build_evidence_bundle
from app.evidence.source_metadata import load_source_metadata
from app.generation.engine import AnswerProviderError, detect_language, generate_answer
from app.llm import LLMProvider, OllamaChatProvider
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.retrieval.hybrid_engine import search_chunks_hybrid
from app.schemas.answer import AnswerRequest, AnswerResponse
from app.schemas.api import ChatResponse, serialize_public_chat_snapshot
from app.schemas.evidence import EvidenceBundle, SourceMetadata
from app.schemas.retrieval import HybridRetrievedChunk
from app.schemas.verification import VerificationResult, VerifiedAnswer
from app.verification.engine import verify_answer_claims
from app.services.contextualization import contextualize_query
from app.services.conversation import (
    ConversationService,
    UserMessageReceipt,
)


HybridRetriever = Callable[..., list[HybridRetrievedChunk]]
MetadataLoader = Callable[..., dict[int, SourceMetadata]]
EvidenceBuilder = Callable[..., EvidenceBundle]
AnswerGenerator = Callable[..., Awaitable[AnswerResponse]]
AnswerVerifier = Callable[..., Awaitable[VerificationResult]]
ProviderFactory = Callable[[], LLMProvider]


class ChatOrchestrationError(RuntimeError):
    """Raised when a pipeline component violates the orchestration contract."""


def _default_provider_factory() -> LLMProvider:
    return OllamaChatProvider.from_settings()


class ChatService:
    """Run retrieval, provenance preparation, generation, then verification.

    The service owns providers it creates from ``provider_factory`` and closes
    them after each request when they expose an async ``aclose`` method. It
    receives the application-owned database runtime; each database operation
    creates and closes its own session. All dependencies can be replaced with
    fakes in offline tests.
    """

    def __init__(
        self,
        *,
        provider_factory: ProviderFactory = _default_provider_factory,
        database: DatabaseRuntime | None = None,
        retriever: HybridRetriever = search_chunks_hybrid,
        metadata_loader: MetadataLoader = load_source_metadata,
        evidence_builder: EvidenceBuilder = build_evidence_bundle,
        answer_generator: AnswerGenerator = generate_answer,
        answer_verifier: AnswerVerifier = verify_answer_claims,
        conversation_service: ConversationService | None = None,
        top_k: int = 5,
    ) -> None:
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        self._provider_factory = provider_factory
        self._database = database
        self._retriever = retriever
        self._metadata_loader = metadata_loader
        self._evidence_builder = evidence_builder
        self._answer_generator = answer_generator
        self._answer_verifier = answer_verifier
        self._conversation_service = conversation_service
        self._top_k = top_k

    @property
    def database(self) -> DatabaseRuntime | None:
        """Return the database runtime bound to this service."""
        return self._database

    def bind_database(self, database: DatabaseRuntime) -> None:
        """Bind the app-owned runtime if this service has no explicit database."""
        if self._database is not None and self._database is not database:
            raise ValueError("ChatService already has a different database runtime")
        self._database = database

    async def handle_chat(self, request: AnswerRequest) -> ChatResponse:
        """Orchestrate a single request without blocking the async event loop."""
        if not isinstance(request, AnswerRequest):
            raise TypeError("request must be an AnswerRequest")

        database = self._database
        if database is None:
            raise DatabaseUnavailableError(
                "Chat requests require an explicitly configured database."
            )
        if database.dialect not in {"sqlite", "postgresql"}:
            raise DatabaseUnavailableError(
                "Chat requests require a supported database backend."
            )

        conversations = self._conversation_service or ConversationService(database)
        language_was_requested = "requested_language" in request.model_fields_set
        if request.conversation_id is None:
            conversation_id = await asyncio.to_thread(
                conversations.create_conversation
            )
        else:
            conversation_id = request.conversation_id

        user_receipt = await asyncio.to_thread(
            conversations.begin_turn,
            conversation_id,
            request.query,
            requested_language=request.requested_language,
            language_was_requested=language_was_requested,
            client_message_id=request.client_message_id,
        )
        if user_receipt.replayed:
            if user_receipt.response_snapshot is None:
                raise ChatOrchestrationError(
                    "Completed request is missing its response snapshot"
                )
            response = ChatResponse.model_validate(user_receipt.response_snapshot)
            if response.conversation_id != conversation_id:
                raise ChatOrchestrationError(
                    "Stored response belongs to a different conversation"
                )
            return response

        try:
            effective_request = request.model_copy(
                update={"requested_language": user_receipt.effective_language}
            )
            return await self._execute_turn(
                request=request,
                effective_request=effective_request,
                conversation_id=conversation_id,
                user_receipt=user_receipt,
                conversations=conversations,
                database=database,
            )
        except asyncio.CancelledError:
            await asyncio.shield(
                asyncio.to_thread(
                    conversations.mark_turn_failed,
                    conversation_id,
                    user_receipt.message_id,
                    processing_started_at=user_receipt.processing_started_at,
                )
            )
            raise
        except Exception:
            await asyncio.to_thread(
                conversations.mark_turn_failed,
                conversation_id,
                user_receipt.message_id,
                processing_started_at=user_receipt.processing_started_at,
            )
            raise

    async def _execute_turn(
        self,
        *,
        request: AnswerRequest,
        effective_request: AnswerRequest,
        conversation_id: UUID,
        user_receipt: UserMessageReceipt,
        conversations: ConversationService,
        database: DatabaseRuntime,
    ) -> ChatResponse:
        contextualized = contextualize_query(request.query, user_receipt.history)
        chunks = await asyncio.to_thread(
            self._retriever,
            contextualized.query,
            top_k=self._top_k,
            database=database,
        )
        document_ids = tuple(dict.fromkeys(chunk.document_id for chunk in chunks))
        source_metadata = await asyncio.to_thread(
            self._metadata_loader,
            document_ids,
            database=database,
        )
        evidence = self._evidence_builder(chunks, source_metadata=source_metadata)

        if contextualized.needs_clarification:
            response = self._clarification_response(
                effective_request, conversation_id, evidence
            )
            await self._persist_response(
                conversations, conversation_id, user_receipt, response
            )
            return response

        try:
            provider = self._provider_factory()
        except Exception as exc:
            raise AnswerProviderError("The configured LLM provider is unavailable") from exc
        try:
            if contextualized.query == request.query:
                draft = await self._answer_generator(
                    effective_request, evidence, provider=provider
                )
            else:
                draft = await self._answer_generator(
                    effective_request,
                    evidence,
                    provider=provider,
                    contextualized_query=contextualized.query,
                )
            verification = await self._answer_verifier(
                draft,
                evidence,
                verifier=provider,
            )
        finally:
            await self._close_provider(provider)

        self._validate_verification_contract(effective_request, verification)
        response = ChatResponse(
            verification=verification,
            evidence=evidence,
            conversation_id=conversation_id,
        )
        if verification.status in {"verified", "partial", "abstained"}:
            await self._persist_response(
                conversations, conversation_id, user_receipt, response
            )
        else:
            await asyncio.to_thread(
                conversations.mark_turn_failed,
                conversation_id,
                user_receipt.message_id,
                processing_started_at=user_receipt.processing_started_at,
            )
        return response

    @staticmethod
    async def _persist_response(
        conversations: ConversationService,
        conversation_id: UUID,
        user_receipt: UserMessageReceipt,
        response: ChatResponse,
    ) -> None:
        await asyncio.to_thread(
            conversations.append_final_response,
            conversation_id,
            user_receipt.message_id,
            response.verification.answer.answer,
            language=response.verification.answer.response_language,
            response_snapshot=(
                serialize_public_chat_snapshot(response)
                if user_receipt.processing_started_at is not None
                else None
            ),
            processing_started_at=user_receipt.processing_started_at,
        )

    @staticmethod
    def _clarification_response(
        request: AnswerRequest,
        conversation_id: UUID,
        evidence: EvidenceBundle,
    ) -> ChatResponse:
        language = (
            detect_language(request.query)
            if request.requested_language == "auto"
            else request.requested_language
        )
        clarification = {
            "english": "Which product or service are you referring to?",
            "hindi": "कृपया बताएं कि आप किस उत्पाद या सेवा के बारे में पूछ रहे हैं।",
            "hinglish": "Aap kis product ya service ke baare mein pooch rahe hain?",
        }
        answer = VerifiedAnswer(
            query=request.query,
            response_language=language,
            status="abstained",
            answer=clarification[language],
            abstention_reason="no_supported_claims",
        )
        return ChatResponse(
            verification=VerificationResult(status="abstained", answer=answer),
            evidence=evidence,
            conversation_id=conversation_id,
        )

    @staticmethod
    async def _close_provider(provider: LLMProvider) -> None:
        close = getattr(provider, "aclose", None)
        if callable(close):
            result = close()
            if inspect.isawaitable(result):
                await result

    @staticmethod
    def _validate_verification_contract(
        request: AnswerRequest, verification: VerificationResult
    ) -> None:
        if not isinstance(verification, VerificationResult):
            raise ChatOrchestrationError(
                "Claim verifier returned an invalid result type"
            )
        final_answer = verification.answer
        if final_answer.query != request.query:
            raise ChatOrchestrationError(
                "Claim verifier returned an answer for a different query"
            )
        if verification.status in {"abstained", "verification_failed"}:
            if final_answer.status != "abstained" or final_answer.claims:
                raise ChatOrchestrationError(
                    "Claim verifier did not fail closed with abstention"
                )
        elif verification.status in {"verified", "partial"}:
            if final_answer.status != "answered" or not final_answer.claims:
                raise ChatOrchestrationError(
                    "Claim verifier returned an invalid successful answer"
                )
        else:  # Defensive if the domain schema gains a new status later.
            raise ChatOrchestrationError("Claim verifier returned an unknown status")


__all__ = ["ChatOrchestrationError", "ChatService"]
