"""Request-scoped orchestration for evidence-first chat."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.evidence.engine import build_evidence_bundle
from app.evidence.source_metadata import load_source_metadata
from app.generation.engine import generate_answer
from app.llm import LLMProvider, OllamaChatProvider
from app.retrieval.database import resolve_database_path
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
DatabasePathResolver = Callable[[Path | str | None], Path]


class ChatOrchestrationError(RuntimeError):
    """Raised when a pipeline component violates the orchestration contract."""


def _default_provider_factory() -> LLMProvider:
    return OllamaChatProvider.from_settings()


class ChatService:
    """Run retrieval, provenance preparation, generation, then verification.

    The service owns providers it creates from ``provider_factory`` and closes
    them after each request when they expose an async ``aclose`` method. Database
    connections remain scoped to the existing retrieval and metadata functions.
    All dependencies can be replaced with fakes in offline tests.
    """

    def __init__(
        self,
        *,
        provider_factory: ProviderFactory = _default_provider_factory,
        retriever: HybridRetriever = search_chunks_hybrid,
        metadata_loader: MetadataLoader = load_source_metadata,
        evidence_builder: EvidenceBuilder = build_evidence_bundle,
        answer_generator: AnswerGenerator = generate_answer,
        answer_verifier: AnswerVerifier = verify_answer_claims,
        path_resolver: DatabasePathResolver = resolve_database_path,
        top_k: int = 5,
    ) -> None:
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        self._provider_factory = provider_factory
        self._retriever = retriever
        self._metadata_loader = metadata_loader
        self._evidence_builder = evidence_builder
        self._answer_generator = answer_generator
        self._answer_verifier = answer_verifier
        self._path_resolver = path_resolver
        self._top_k = top_k

    async def handle_chat(self, request: AnswerRequest) -> ChatResponse:
        """Orchestrate a single request without blocking the async event loop."""
        if not isinstance(request, AnswerRequest):
            raise TypeError("request must be an AnswerRequest")

        # Resolve once and share this same absolute path with both DB operations.
        database_path = self._path_resolver(None)
        chunks = await asyncio.to_thread(
            self._retriever,
            request.query,
            top_k=self._top_k,
            db_path=database_path,
        )
        document_ids = tuple(dict.fromkeys(chunk.document_id for chunk in chunks))
        source_metadata = await asyncio.to_thread(
            self._metadata_loader,
            document_ids,
            db_path=database_path,
        )
        evidence = self._evidence_builder(chunks, source_metadata=source_metadata)

        provider = self._provider_factory()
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
