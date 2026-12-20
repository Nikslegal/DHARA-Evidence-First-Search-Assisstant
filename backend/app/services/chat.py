from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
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

logger = logging.getLogger(__name__)


HybridRetriever = Callable[..., list[HybridRetrievedChunk]]
MetadataLoader = Callable[..., dict[int, SourceMetadata]]
EvidenceBuilder = Callable[..., EvidenceBundle]
AnswerGenerator = Callable[..., Awaitable[AnswerResponse]]
AnswerVerifier = Callable[..., Awaitable[VerificationResult]]
ProviderFactory = Callable[[], LLMProvider]

_QUERY_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_QUERY_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "for", "from", "how",
    "in", "is", "of", "on", "or", "the", "to", "what", "which", "with",
    "au", "bank",
})
_GENERIC_PRODUCT_TERMS = frozenset({"account", "accounts", "bank", "savings", "opening", "open"})
_CAMPAIGN_CONTEXT_TERMS = frozenset({
    "campaign", "campaigns", "reward", "rewards", "promotion", "promotional",
})
_CAMPAIGN_IDENTITY_GENERIC_TERMS = frozenset({
    "au", "small", "finance", "bank", "royale", "campaign", "campaigns",
    "reward", "rewards", "promotion", "promotional", "eligibility",
    "eligible", "criteria", "criterion", "account", "accounts", "benefit",
    "benefits", "terms", "conditions", "tnc",
})
_SPECIALIZED_ACCOUNT_TERMS = frozenset({"kisan", "nre", "nro"})
_ELIGIBILITY_INTENT_TERMS = frozenset({
    "eligible", "eligibility", "criteria", "criterion", "qualification",
    "qualifications",
})
_FOLLOW_UP_RE = re.compile(
    r"^\s*(?:(?:and\s+)?(?:what|how)\s+about\b"
    r"|(?:and\s+)?(?:what\s+is|what\s+are)\s+(?:its|their|that|those)\b"
    r"|(?:and\s+)?(?:the\s+)?same\s+(?:for|with|as)\b"
    r"|(?:and\s+)?(?:for|with|about)\s+(?:it|that|those|these|they|them|there|their)\b"
    r"|(?:can|could)\s+you\s+(?:explain|describe|translate)\s+(?:it|that|this)\b)",
    re.IGNORECASE,
)


def resolve_retrieval_query(request: AnswerRequest) -> str:
    """Deterministically add recent user-question context to elliptical follow-ups."""
    query = request.query
    if not request.history or not _FOLLOW_UP_RE.search(query):
        return query
    # A new named product is self-contained and must not inherit the previous
    # product's topic (for example, switching from savings to current accounts).
    if re.match(r"^\s*(?:and\s+)?what\s+about\s+(?:a\s+)?current\s+account\b", query, re.I):
        return query
    prior_questions = [
        message.content.strip()
        for message in request.history
        if message.role == "user" and message.content.strip()
    ][-2:]
    # Keep the literal latest question intact so context can clarify, never replace intent.
    return " ".join((*prior_questions, query)) if prior_questions else query


def _evidence_relevance_query(request: AnswerRequest) -> str:
    """Use resolved history context so follow-ups retain their topic."""
    resolved = resolve_retrieval_query(request)
    if resolved != request.query:
        return resolved
    if request.history:
        prior_user_questions = [
            message.content.strip()
            for message in request.history
            if message.role == "user" and message.content.strip()
        ]
        if prior_user_questions and len(request.query.split()) <= 8:
            return f"{prior_user_questions[-1]} {request.query}"
    return request.query


def _relevant_evidence_bundle(
    query: str,
    bundle: EvidenceBundle,
    *,
    has_history: bool = False,
) -> EvidenceBundle:
    """Keep evidence with query overlap and focus-term relevance."""
    query_terms = {
        token.casefold() for token in _QUERY_TOKEN_RE.findall(query)
        if len(token) > 1 and token.casefold() not in _QUERY_STOPWORDS
    }
    query_focus_terms = query_terms - _GENERIC_PRODUCT_TERMS
    query_requests_eligibility = bool(query_terms & _ELIGIBILITY_INTENT_TERMS)

    def campaign_source_terms(item) -> tuple[bool, set[str]]:
        title_terms = {
            token.casefold() for token in _QUERY_TOKEN_RE.findall(item.title or "")
        }
        url = item.citation.url.casefold()
        source_is_campaign = (
            "/campaign/" in url
            or bool(title_terms & {"campaign", "campaigns", "reward", "rewards"})
        )
        identity = title_terms - _CAMPAIGN_IDENTITY_GENERIC_TERMS
        if not identity and "/campaign/" in url:
            path_tokens = set(_QUERY_TOKEN_RE.findall(url.split("/campaign/", 1)[1]))
            identity = path_tokens - _CAMPAIGN_IDENTITY_GENERIC_TERMS
        return source_is_campaign, identity

    campaign_sources = [
        (item, *campaign_source_terms(item)) for item in bundle.evidence
    ]
    query_campaign_terms = query_terms - _CAMPAIGN_IDENTITY_GENERIC_TERMS
    matching_campaigns = {
        item.citation.citation_id
        for item, is_campaign_source, identity in campaign_sources
        if is_campaign_source
        and identity
        and len(identity & query_campaign_terms) >= min(2, len(identity))
    }
    query_requests_campaign = bool(query_terms & _CAMPAIGN_CONTEXT_TERMS) or bool(
        matching_campaigns
    )
    retained = []
    min_overlap = 0.15 if has_history else 0.5
    for item, is_campaign_source, _identity in campaign_sources:
        title_terms = {
            token.casefold() for token in _QUERY_TOKEN_RE.findall(item.title or "")
        }
        specialized_account_terms = title_terms & _SPECIALIZED_ACCOUNT_TERMS
        if specialized_account_terms and not specialized_account_terms & query_terms:
            continue

        source_context = " ".join((item.title or "", item.citation.url, item.category))
        context_terms = {
            token.casefold() for token in _QUERY_TOKEN_RE.findall(source_context)
        }
        item_terms = {
            token.casefold() for token in _QUERY_TOKEN_RE.findall(item.text)
        } | context_terms
        campaign_specific = is_campaign_source or bool(
            item_terms & _CAMPAIGN_CONTEXT_TERMS
        )
        overlap = len(query_terms & item_terms) / len(query_terms) if query_terms else 0.0
        focus_overlap = (
            len(query_focus_terms & item_terms) / len(query_focus_terms)
            if query_focus_terms else 1.0
        )
        eligibility_match = (
            query_requests_eligibility
            and bool(item_terms & _ELIGIBILITY_INTENT_TERMS)
            and bool(item_terms & (query_terms & _GENERIC_PRODUCT_TERMS))
        )
        # Retrieval rank identifies candidates only. Vector similarity cannot
        # bypass the same topical relevance checks used for lexical candidates.
        exact_campaign_match = item.citation.citation_id in matching_campaigns
        campaign_allowed = (
            exact_campaign_match if query_requests_campaign else not campaign_specific
        )
        if (
            campaign_allowed
            and (
                eligibility_match
                or (overlap >= min_overlap and focus_overlap >= min_overlap)
            )
        ):
            retained.append(item)
    if len(retained) == len(bundle.evidence):
        return bundle
    retained_citations = {item.citation.citation_id for item in retained}
    return bundle.model_copy(update={
        "status": "prepared" if retained else "no_retrieval_results",
        "abstention_reason": None if retained else "no_evidence",
        "evidence": tuple(retained),
        "citations": tuple(
            citation for citation in bundle.citations
            if citation.citation_id in retained_citations
        ),
    })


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
        request_started = time.perf_counter()
        try:
            return await self._handle_chat(request)
        finally:
            logger.info(
                "chat_stage=total_request duration_ms=%.3f",
                (time.perf_counter() - request_started) * 1000,
            )

    async def _handle_chat(self, request: AnswerRequest) -> ChatResponse:
        """Run chat stages; the public wrapper records total duration."""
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

        stage_started = time.perf_counter()
        retrieval_query = resolve_retrieval_query(request)
        try:
            chunks = await asyncio.to_thread(
                self._retriever,
                retrieval_query,
                top_k=self._top_k,
                database=database,
            )
        finally:
            logger.info(
                "chat_stage=retrieval duration_ms=%.3f",
                (time.perf_counter() - stage_started) * 1000,
            )
        document_ids = tuple(dict.fromkeys(chunk.document_id for chunk in chunks))
        stage_started = time.perf_counter()
        try:
            source_metadata = await asyncio.to_thread(
                self._metadata_loader,
                document_ids,
                database=database,
            )
        finally:
            logger.info(
                "chat_stage=metadata_loading duration_ms=%.3f",
                (time.perf_counter() - stage_started) * 1000,
            )
        stage_started = time.perf_counter()
        try:
            evidence = self._evidence_builder(chunks, source_metadata=source_metadata)
            # Retrieval can use history to resolve an elliptical question. The
            # evidence gate uses resolved history context on follow-up turns so
            # valid retrieved chunks are not discarded.
            evidence = _relevant_evidence_bundle(
                _evidence_relevance_query(request),
                evidence,
                has_history=bool(request.history),
            )
        finally:
            logger.info(
                "chat_stage=evidence_preparation duration_ms=%.3f",
                (time.perf_counter() - stage_started) * 1000,
            )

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