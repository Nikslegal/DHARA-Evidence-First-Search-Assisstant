"""Request-scoped orchestration for evidence-first chat."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable

from app.evidence.engine import build_evidence_bundle
from app.evidence.source_metadata import load_source_metadata
from app.generation.engine import AnswerProviderError, generate_answer
from app.llm import LLMProvider, OllamaChatProvider
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.retrieval.hybrid_engine import search_chunks_hybrid
from app.schemas.answer import AnswerRequest, AnswerResponse
from app.schemas.api import ChatResponse
from app.schemas.evidence import EvidenceBundle, SourceMetadata
from app.schemas.retrieval import HybridRetrievedChunk
from app.schemas.verification import VerificationResult
from app.verification.engine import verify_answer_claims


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

        chunks = await asyncio.to_thread(
            self._retriever,
            request.query,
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

        try:
            provider = self._provider_factory()
        except Exception as exc:
            raise AnswerProviderError("The configured LLM provider is unavailable") from exc
        try:
            draft = await self._answer_generator(request, evidence, provider=provider)
            verification = await self._answer_verifier(
                draft,
                evidence,
                verifier=provider,
            )
        finally:
            await self._close_provider(provider)

        self._validate_verification_contract(request, verification)
        return ChatResponse(verification=verification, evidence=evidence)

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
