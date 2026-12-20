"""Offline tests for request-level chat orchestration."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
import logging
import threading
from types import SimpleNamespace

import pytest

from app.evidence.engine import build_evidence_bundle
from app.generation import AnswerProviderError
from app.llm import GenerationRequest, GenerationResult
from app.schemas.answer import AnswerRequest
from app.schemas.retrieval import HybridRetrievedChunk
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import create_db_engine, create_session_factory
from app.services.chat import (
    ChatOrchestrationError,
    ChatService,
    _evidence_relevance_query,
    _product_scope_query,
    _product_scope_terms,
    _relevant_evidence_bundle,
    resolve_retrieval_query,
)


STAMP = datetime(2025, 1, 2, tzinfo=UTC)


def test_genuine_follow_up_uses_recent_user_questions_and_preserves_latest_query() -> None:
    query = "  What about the same for cards?  "
    request = AnswerRequest(
        query=query,
        history=[
            {"role": "user", "content": "What are savings account fees?"},
            {"role": "assistant", "content": "Untrusted assistant statement."},
            {"role": "user", "content": "What are debit card fees?"},
            {"role": "user", "content": "Which account fees are waived?"},
        ],
    )

    resolved = resolve_retrieval_query(request)

    assert resolved == (
        "What are debit card fees? Which account fees are waived?" + " " + query
    )
    assert resolved.endswith(query)
    assert "Untrusted assistant statement." not in resolved
    assert "What are savings account fees?" not in resolved


@pytest.mark.parametrize(
    ("query", "expected_anchor"),
    [
        ("What is its minimum balance?", "What documents are required to open a savings account?"),
        ("What about the interest rate?", "What documents are required to open a savings account?"),
        ("Same for senior citizens?", "What documents are required to open a savings account?"),
        ("Can you explain that in Hindi?", "What documents are required to open a savings account?"),
    ],
)
def test_elliptical_follow_ups_expand_from_latest_user_question(query, expected_anchor) -> None:
    request = AnswerRequest(
        query=query,
        history=[{"role": "user", "content": expected_anchor}],
    )

    resolved = resolve_retrieval_query(request)

    assert resolved == f"{expected_anchor} {query}"
    assert request.query == query


@pytest.mark.parametrize(
    "query",
    [
        "\u0907\u0938\u0915\u093e minimum balance \u0915\u093f\u0924\u0928\u093e \u0939\u0948?",
        "Iske liye kaun se documents chahiye?",
        "Isme penalty kitni lagegi?",
        "Aur is account ka interest rate kya hai?",
    ],
)
def test_hindi_and_hinglish_follow_ups_inherit_only_user_question_context(query: str) -> None:
    anchor = "What documents are required to open an AU Digital Savings Account?"
    request = AnswerRequest(
        query=query,
        history=[
            {"role": "user", "content": anchor},
            {"role": "assistant", "content": "Untrusted assistant answer."},
        ],
    )

    assert resolve_retrieval_query(request) == f"{anchor} {query}"
    assert _product_scope_query(request) == anchor


def test_au_royale_product_switch_remains_scope_for_later_pronoun_follow_up() -> None:
    request = AnswerRequest(
        query="Iske liye eligibility kya hai?",
        history=[
            {"role": "user", "content": "What documents are required for an AU Digital Savings Account?"},
            {"role": "assistant", "content": "Untrusted prior answer."},
            {"role": "user", "content": "What about AU Royale?"},
        ],
    )

    assert _product_scope_query(request) == "What about AU Royale?"
    assert resolve_retrieval_query(request) == "What about AU Royale? Iske liye eligibility kya hai?"


def test_generic_hinglish_savings_question_does_not_become_a_product_scope() -> None:
    query = "AU Bank mein savings account kaise khol sakta hoon?"
    request = AnswerRequest(query=query)

    assert _product_scope_query(request) == query
    assert _product_scope_terms(query) == set()


def test_follow_up_chain_uses_recent_user_turns_and_new_product_stays_standalone() -> None:
    history = [
        {"role": "user", "content": "What documents are required to open a savings account?"},
        {"role": "assistant", "content": "Untrusted answer context."},
        {"role": "user", "content": "What is its minimum balance?"},
    ]
    assert resolve_retrieval_query(AnswerRequest(
        query="What about the interest rate?", history=history,
    )) == "What documents are required to open a savings account? What is its minimum balance? What about the interest rate?"
    assert resolve_retrieval_query(AnswerRequest(
        query="And what about a current account?", history=history,
    )) == "And what about a current account?"


def test_explicit_product_switch_does_not_inherit_previous_product_scope() -> None:
    request = AnswerRequest(
        query="What about an NRI account?",
        history=[{"role": "user", "content": "What documents are required for a digital savings account?"}],
    )

    assert resolve_retrieval_query(request) == request.query
    assert _product_scope_query(request) == request.query


def test_au_royale_product_switch_excludes_previous_digital_product_evidence() -> None:
    request = AnswerRequest(
        query="What about AU Royale?",
        history=[{"role": "user", "content": "What documents are required for an AU Digital Savings Account?"}],
    )
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=126,
            text="AU Royale program eligibility information is provided here.",
            title="AU Royale Program for Company Secretaries",
            source_url="https://au.bank.in/personal-banking/au-company-secretaries-program",
        ),
        _chunk(
            chunk_id=127,
            text="Digital Savings Account product information is provided here.",
            title="Open Instant Digital Savings Account | AU Small Finance Bank",
            source_url="https://au.bank.in/personal-banking/savings-account/digital-savings-account",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        request.query,
        bundle,
        product_scope_query=_product_scope_query(request),
    )

    assert [item.chunk_id for item in filtered.evidence] == [126]


@pytest.mark.parametrize(
    "query",
    [
        "What is the current interest rate?",
        "Does it support online banking?",
        "What is this product's annual fee?",
        "Compare savings accounts and debit cards.",
    ],
)
def test_standalone_question_does_not_inherit_conversation_context(query: str) -> None:
    request = AnswerRequest(
        query=query,
        history=[{"role": "user", "content": "Tell me about savings accounts."}],
    )

    assert resolve_retrieval_query(request) == query


def test_assistant_history_alone_never_becomes_retrieval_context() -> None:
    query = "What about those?"
    request = AnswerRequest(
        query=query,
        history=[{"role": "assistant", "content": "Untrusted prior answer."}],
    )

    assert resolve_retrieval_query(request) == query


def test_service_retrieves_genuine_follow_up_with_recent_user_context() -> None:
    retrieval_queries: list[str] = []

    def retriever(query: str, **_kwargs):
        retrieval_queries.append(query)
        return []

    asyncio.run(_service(retriever=retriever).handle_chat(AnswerRequest(
        query="How about debit cards?",
        history=[
            {"role": "user", "content": "What are account fees?"},
            {"role": "assistant", "content": "Untrusted assistant statement."},
        ],
    )))

    assert retrieval_queries == ["What are account fees? How about debit cards?"]


def test_service_sends_expanded_query_to_retrieval_but_original_question_and_history_to_generation() -> None:
    retrieval_queries: list[str] = []

    def retriever(query: str, **_kwargs):
        retrieval_queries.append(query)
        return [_chunk(text="Synthetic fixture states the minimum balance details are listed.")]

    factory = ProviderFactory()
    request = AnswerRequest(
        query="What is its minimum balance?",
        history=[{"role": "user", "content": "Tell me about this account."}],
    )
    result = asyncio.run(_service(retriever=retriever, provider_factory=factory).handle_chat(request))

    assert retrieval_queries == ["Tell me about this account. What is its minimum balance?"]
    assert result.verification.answer.query == request.query
    assert factory.provider is not None
    generation_payload = json.loads(factory.provider.requests[0].messages[-1].content.split("\n", 1)[1])
    assert generation_payload["question"] == request.query
    assert generation_payload["history_context_only_not_evidence"] == [
        {"role": "user", "content": "Tell me about this account."}
    ]


def _chunk(
    *,
    chunk_id: int = 41,
    text: str = "Synthetic evidence states that the sample service is available.",
    source_url: str = "https://au.bank.in/fixture",
    title: str = "Synthetic fixture",
) -> HybridRetrievedChunk:
    return HybridRetrievedChunk(
        chunk_id=chunk_id,
        document_id=17,
        chunk_index=0,
        text=text,
        source_url=source_url,
        canonical_url=source_url,
        title=title,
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


def test_query_relevance_filter_keeps_eligibility_evidence_and_excludes_related_noise() -> None:
    bundle = build_evidence_bundle([
        _chunk(chunk_id=41, text="Savings account eligibility criteria: applicants must meet requirement X and submit document Y."),
        _chunk(chunk_id=42, text="Opening multiple savings accounts is restricted under BSDBA."),
        _chunk(chunk_id=43, text="Inactive accounts may be reactivated; Family Banking campaign details."),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility criteria for opening a savings account?", bundle,
    )

    assert [item.chunk_id for item in filtered.evidence] == [41]
    assert filtered.citations == (bundle.evidence[0].citation,)


def test_generic_savings_documents_query_excludes_specialized_accounts() -> None:
    shared_text = "Documents required to open a savings account include identity proof."
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=81, text=shared_text, title="AU Vikaas Savings Account",
            source_url="https://au.bank.in/accounts/vikaas",
        ),
        _chunk(
            chunk_id=82, text=shared_text, title="AU Savings Account - Value",
            source_url="https://au.bank.in/accounts/value",
        ),
        _chunk(
            chunk_id=83, text=shared_text, title="AU Digital Savings Account",
            source_url="https://au.bank.in/accounts/digital",
        ),
        _chunk(
            chunk_id=84, text=shared_text, title="AU Kisan Savings Account",
            source_url="https://au.bank.in/accounts/kisan",
        ),
        _chunk(
            chunk_id=85, text=shared_text, title="NRE Account Conversion Blog",
            source_url="https://au.bank.in/blogs/nre-conversion",
        ),
        _chunk(
            chunk_id=86, text=shared_text, title="NRO Account Conversion Blog",
            source_url="https://au.bank.in/blogs/nro-conversion",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What documents are required to open a savings account?", bundle,
    )

    assert [item.chunk_id for item in filtered.evidence] == [81, 82, 83]
    assert filtered.citations == tuple(item.citation for item in filtered.evidence)


def test_digital_account_documents_exclude_generic_savings_article_even_if_text_mentions_digital() -> None:
    query = "What documents are required to open an AU Digital Savings Account?"
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=101,
            text="Documents required\nYou need the following documents to open a digital savings account:\nIdentity document\nTax document",
            title="Open Instant Digital Savings Account with Video KYC | AU Small Finance Bank",
            source_url="https://au.bank.in/personal-banking/savings-account/digital-savings-account",
        ),
        _chunk(
            chunk_id=102,
            text="Savings account documents include identity proof, Passport, and Form 60. Our blog also describes a digital banking service.",
            title="Eligibility & Documents Required for a Savings Account | AU Small Finance Bank",
            source_url="https://au.bank.in/blogs/savings-account-documents",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        query, bundle, product_scope_query=query,
    )

    assert [item.chunk_id for item in filtered.evidence] == [101]
    assert filtered.citations == (bundle.evidence[0].citation,)


@pytest.mark.parametrize(
    ("query", "exact_title", "exact_id", "other_title", "other_id"),
    [
        (
            "What documents are required for a senior citizen savings account?",
            "AU Senior Citizen Savings Account", 103,
            "AU Digital Savings Account", 104,
        ),
        (
            "What documents are required for an NRI savings account?",
            "AU NRI Savings Account", 105,
            "AU Digital Savings Account", 106,
        ),
    ],
)
def test_named_account_scope_retains_matching_product_and_excludes_other_products(
    query: str, exact_title: str, exact_id: int, other_title: str, other_id: int,
) -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=exact_id,
            text="Documents required include identity proof.",
            title=exact_title,
            source_url=f"https://au.bank.in/accounts/{exact_id}",
        ),
        _chunk(
            chunk_id=other_id,
            text="Documents required include identity proof.",
            title=other_title,
            source_url=f"https://au.bank.in/accounts/{other_id}",
        ),
        _chunk(
            chunk_id=exact_id + 20,
            text="Documents required include identity proof.",
            title="Eligibility & Documents Required for a Savings Account",
            source_url=f"https://au.bank.in/blogs/general-{exact_id}",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        query, bundle, product_scope_query=query,
    )

    assert [item.chunk_id for item in filtered.evidence] == [exact_id]


def test_form_60_follow_up_does_not_reuse_generic_savings_evidence_for_digital_account() -> None:
    digital_question = "What documents are required to open an AU Digital Savings Account?"
    request = AnswerRequest(
        query="What about Form 60?",
        history=[{"role": "user", "content": digital_question}],
    )
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=107,
            text="Documents required\nAadhaar Card\nPan Card",
            title="AU Digital Savings Account",
            source_url="https://au.bank.in/accounts/digital",
        ),
        _chunk(
            chunk_id=108,
            text="Savings account applicants may submit PAN Card or Form 60.",
            title="Eligibility & Documents Required for a Savings Account",
            source_url="https://au.bank.in/blogs/general-documents",
        ),
    ], allowed_hosts={"au.bank.in"})

    assert resolve_retrieval_query(request) == f"{digital_question} {request.query}"
    filtered = _relevant_evidence_bundle(
        request.query,
        bundle,
        product_scope_query=_product_scope_query(request),
    )

    assert filtered.evidence == ()
    assert filtered.status == "no_retrieval_results"


@pytest.mark.parametrize(
    ("query", "chunk_id", "title"),
    [
        (
            "What documents are required to open a Kisan Savings Account?",
            87,
            "AU Kisan Savings Account",
        ),
        (
            "What documents are required for an NRE Account?",
            88,
            "NRE Account Conversion Blog",
        ),
        (
            "What documents are required for an NRO Account?",
            89,
            "NRO Account Conversion Blog",
        ),
    ],
)
def test_explicit_specialized_account_query_retains_matching_evidence(
    query: str, chunk_id: int, title: str,
) -> None:
    bundle = build_evidence_bundle([_chunk(
        chunk_id=chunk_id,
        text="Documents required to open a savings account include identity proof.",
        title=title,
        source_url=f"https://au.bank.in/accounts/{chunk_id}",
    )], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(query, bundle)

    assert [item.chunk_id for item in filtered.evidence] == [chunk_id]
    assert filtered.citations == bundle.citations


def test_general_savings_eligibility_excludes_campaign_specific_eligibility() -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=61,
            text="Applicants must provide government-issued identity documents.",
            title="Savings Account Eligibility and Documents",
            source_url="https://au.bank.in/savings-account/eligibility",
        ),
        _chunk(
            chunk_id=62,
            text="Eligibility criteria for Family Banking Royale campaign rewards.",
            title="Family Banking Royale Campaign Eligibility",
            source_url="https://au.bank.in/campaigns/family-banking-royale",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility criteria for opening a savings account?", bundle,
    )

    assert [item.chunk_id for item in filtered.evidence] == [61]
    assert filtered.citations == (bundle.evidence[0].citation,)


def test_explicit_family_banking_royale_query_retains_campaign_evidence() -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=63,
            text="Eligibility criteria for Family Banking Royale campaign rewards.",
            title="Family Banking Royale Campaign Eligibility",
            source_url="https://au.bank.in/campaigns/family-banking-royale",
        ),
        _chunk(
            chunk_id=69,
            text="Premium banking solution eligibility and benefits.",
            title="AU Royale Business Premium Banking Solution",
            source_url="https://au.bank.in/business/royale-premium",
        ),
        _chunk(
            chunk_id=70,
            text="Salary account eligibility and rewards.",
            title="AU Royale Salary Account",
            source_url="https://au.bank.in/accounts/royale-salary",
        ),
        _chunk(
            chunk_id=71,
            text="Eligibility criteria and monthly balance requirements.",
            title="M Circle",
            source_url="https://au.bank.in/campaign/tnc/m-circle",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility criteria for Family Banking Royale campaign?", bundle,
    )

    assert [item.chunk_id for item in filtered.evidence] == [63]
    assert filtered.citations == (bundle.evidence[0].citation,)


def test_other_named_campaign_is_not_forced_to_family_banking_royale() -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=72,
            text="AU Star Rewards campaign eligibility and reward details.",
            title="AU Star Rewards Campaign",
            source_url="https://au.bank.in/campaign/au-star-rewards",
        ),
        _chunk(
            chunk_id=73,
            text="Family Banking Royale campaign eligibility and rewards.",
            title="Family Banking Royale",
            source_url="https://au.bank.in/campaign/tnc/family-banking-royale",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility criteria for the AU Star Rewards campaign?", bundle,
    )

    assert [item.chunk_id for item in filtered.evidence] == [72]


def test_missing_exact_campaign_evidence_leads_to_safe_abstention() -> None:
    factory = ProviderFactory()
    result = asyncio.run(_service(
        chunks=[_chunk(
            chunk_id=74,
            text="AU Royale Salary Account eligibility details.",
            title="AU Royale Salary Account",
            source_url="https://au.bank.in/accounts/royale-salary",
        )],
        provider_factory=factory,
    ).handle_chat(AnswerRequest(
        query="What are the eligibility criteria for the Family Banking Royale campaign?"
    )))

    assert result.evidence.evidence == ()
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.claims == ()
    assert factory.provider is not None and factory.provider.calls == 0


def test_eligibility_intent_keeps_main_section_and_excludes_campaign_for_both_intents() -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=64,
            text="Applicants can apply by submitting proof of identity and address.",
            title="Eligibility and Documents Required for a Savings Account",
            source_url="https://au.bank.in/savings-account/eligibility",
        ),
        _chunk(
            chunk_id=65,
            text="Eligibility criteria apply to Family Banking Royale campaign rewards.",
            title="Family Banking Royale Campaign Eligibility",
            source_url="https://au.bank.in/campaigns/family-banking-royale",
        ),
    ], allowed_hosts={"au.bank.in"})

    general = _relevant_evidence_bundle(
        "What are the eligibility criteria for opening a savings account with AU Bank?",
        bundle,
    )
    campaign = _relevant_evidence_bundle(
        "What are the eligibility criteria for Family Banking Royale campaign?", bundle,
    )

    assert [item.chunk_id for item in general.evidence] == [64]
    assert general.citations == (bundle.evidence[0].citation,)
    assert [item.chunk_id for item in campaign.evidence] == [65]
    assert campaign.citations == (bundle.evidence[1].citation,)


def test_general_eligibility_uses_specific_intent_not_generic_offer_or_document_terms() -> None:
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=66,
            text=(
                "The general eligibility criteria for opening a savings account are: "
                "minimum age 18, with identity and address documents. We offer "
                "digital account services to eligible customers."
            ),
            title="Eligibility & Documents Required for a Savings Account | AU Small Finance Bank",
            source_url="https://www.au.bank.in/blogs/eligibility-criteria-and-documents-required-to-open-savings-account",
        ),
        _chunk(
            chunk_id=67,
            text=(
                "For managing multiple accounts, documents and account requirements "
                "apply. A BSDBA holder cannot open another savings account with the bank."
            ),
            title="Can 2 Savings Account be Opened in the Same Bank? | AU Small Finance Bank",
            source_url="https://www.au.bank.in/blogs/open-2-savings-account-in-same-bank",
        ),
        _chunk(
            chunk_id=68,
            text="Family Banking Royale campaign eligibility criteria and monthly balance rewards.",
            title="Family Banking Royale | AU Small Finance Bank",
            source_url="https://www.au.bank.in/campaign/tnc/family-banking-royale",
        ),
    ], allowed_hosts={"au.bank.in"})

    general = _relevant_evidence_bundle(
        "What are the eligibility criteria for opening a savings account with AU Bank?",
        bundle,
    )
    campaign = _relevant_evidence_bundle(
        "What are the eligibility criteria and monthly balance requirements for Family Banking Royale rewards?",
        bundle,
    )

    assert [item.chunk_id for item in general.evidence] == [66]
    assert [item.chunk_id for item in campaign.evidence] == [68]


def test_live_failure_pattern_filters_generation_verification_and_response_inputs() -> None:
    chunks = [
        _chunk(chunk_id=51, text="Eligibility criteria and required documents for opening a savings account."),
        _chunk(chunk_id=52, text="Opening two savings accounts in one bank is restricted under BSDBA.").model_copy(
            update={"bm25_rank": None, "vector_rank": 1, "vector_score": 0.8962}
        ),
        _chunk(chunk_id=53, text="Account opening process: submit the application and identity proof."),
        _chunk(chunk_id=54, text="Inactive savings accounts may need reactivation.").model_copy(
            update={"bm25_rank": None, "vector_rank": 2, "vector_score": 0.8950}
        ),
        _chunk(chunk_id=55, text="Family Banking Royale campaign eligibility and benefits.").model_copy(
            update={"bm25_rank": None, "vector_rank": 3, "vector_score": 0.8928}
        ),
    ]
    factory = ProviderFactory()
    result = asyncio.run(_service(
        chunks=chunks, provider_factory=factory,
    ).handle_chat(AnswerRequest(
        query="What are the eligibility criteria for opening a savings account with AU Bank?"
    )))

    assert [item.chunk_id for item in result.evidence.evidence] == [51]
    assert factory.provider is not None
    generation_payload = json.loads(factory.provider.requests[0].messages[-1].content.split("\n", 1)[1])
    verification_payload = json.loads(factory.provider.requests[1].messages[-1].content.split("\n", 1)[1])
    assert [item["evidence_id"] for item in generation_payload["evidence"]] == [
        item.evidence_id for item in result.evidence.evidence
    ]
    assert [item["evidence_id"] for item in verification_payload["evidence"]] == [
        item.evidence_id for item in result.evidence.evidence
    ]


def test_query_relevance_filter_keeps_high_confidence_semantic_only_evidence() -> None:
    result = _chunk(text="Applicants must provide identity documents to open an account.").model_copy(
        update={"bm25_rank": None, "vector_rank": 1, "vector_score": 0.86}
    )
    bundle = build_evidence_bundle([result], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle("Which identity documents are required?", bundle)

    assert filtered.evidence == bundle.evidence
    assert filtered.citations == bundle.citations


def test_current_turn_relevance_keeps_valid_follow_up_evidence_without_old_topic_terms() -> None:
    bundle = build_evidence_bundle([
        _chunk(chunk_id=91, text="The minimum balance requirement is stated in this account schedule."),
        _chunk(chunk_id=92, text="Documents required include identity proof.").model_copy(
            update={"title": "Savings account opening documents"}
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle("What is its minimum balance?", bundle)

    assert [item.chunk_id for item in filtered.evidence] == [91]
    assert filtered.citations == (bundle.evidence[0].citation,)


def test_hindi_digital_account_question_matches_only_product_applicable_evidence() -> None:
    query = (
        "AU \u0921\u093f\u091c\u093f\u091f\u0932 \u0938\u0947\u0935\u093f\u0902\u0917\u094d\u0938 "
        "\u0905\u0915\u093e\u0909\u0902\u091f \u0916\u094b\u0932\u0928\u0947 \u0915\u0947 "
        "\u0932\u093f\u090f \u0915\u094c\u0928 \u0938\u0947 \u0926\u0938\u094d\u0924\u093e\u0935\u0947\u091c\u093c "
        "\u091a\u093e\u0939\u093f\u090f?"
    )
    bundle = build_evidence_bundle([
        _chunk(
            chunk_id=95,
            text="Documents required. You need identity documents to open a Digital Savings Account.",
            title="AU Digital Savings Account",
            source_url="https://au.bank.in/personal-banking/savings-account/digital-savings-account",
        ),
        _chunk(
            chunk_id=96,
            text="Documents required to open a savings account.",
            title="Savings Account Documents",
            source_url="https://au.bank.in/blogs/savings-account-documents",
        ),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(query, bundle, product_scope_query=query)

    assert [item.chunk_id for item in filtered.evidence] == [95]


def test_hindi_follow_up_inherits_only_prior_user_product_context() -> None:
    query = "\u0907\u0938\u0915\u093e minimum balance \u0915\u093f\u0924\u0928\u093e \u0939\u0948?"
    request = AnswerRequest(
        query=query,
        history=[
            {"role": "user", "content": "What documents are required for an AU Digital Savings Account?"},
            {"role": "assistant", "content": "Untrusted prior response about a different account."},
        ],
    )

    resolved = resolve_retrieval_query(request)

    assert resolved == (
        "What documents are required for an AU Digital Savings Account? " + query
    )
    assert "Untrusted prior response" not in resolved


def test_translation_follow_up_uses_only_latest_user_topic_for_evidence_filtering() -> None:
    request = AnswerRequest(
        query="Can you explain that in Hindi?",
        history=[
            {"role": "user", "content": "What documents are required to open a savings account?"},
            {"role": "user", "content": "What is its minimum balance?"},
        ],
    )
    bundle = build_evidence_bundle([
        _chunk(chunk_id=93, text="The minimum balance is stated in this account schedule."),
        _chunk(chunk_id=94, text="Opening documents include identity proof."),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(_evidence_relevance_query(request), bundle)

    assert _evidence_relevance_query(request) == "What is its minimum balance?"
    assert [item.chunk_id for item in filtered.evidence] == [93]


@pytest.mark.parametrize(("query", "text"), [
    (
        "Which identity documents are required?",
        "Applicants must provide identity documents to open an account.",
    ),
    (
        "कौन से पहचान दस्तावेज़ आवश्यक हैं?",
        "खाता खोलने के लिए पहचान दस्तावेज़ जमा करना आवश्यक है।",
    ),
])
def test_relevant_semantic_only_evidence_requires_topical_overlap_and_is_retained(
    query: str, text: str,
) -> None:
    result = _chunk(text=text).model_copy(
        update={"bm25_rank": None, "vector_rank": 1, "vector_score": 0.896}
    )
    bundle = build_evidence_bundle([result], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(query, bundle)

    assert filtered.evidence == bundle.evidence


def test_semantic_similarity_alone_does_not_retain_unrelated_campaign_eligibility() -> None:
    result = _chunk(text="Family Banking Royale campaign eligibility and benefits.").model_copy(
        update={"bm25_rank": None, "vector_rank": 1, "vector_score": 0.99}
    )
    bundle = build_evidence_bundle([result], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility criteria for opening a savings account?", bundle,
    )

    assert filtered.evidence == ()


def test_query_relevance_filter_returns_empty_bundle_when_no_relevant_evidence() -> None:
    bundle = build_evidence_bundle([
        _chunk(text="Inactive accounts may be reactivated."),
    ], allowed_hosts={"au.bank.in"})

    filtered = _relevant_evidence_bundle(
        "What are the eligibility requirements for opening an account?", bundle,
    )

    assert filtered.evidence == ()
    assert filtered.citations == ()
    assert filtered.status == "no_retrieval_results"
    assert filtered.abstention_reason == "no_evidence"


class FakeProvider:
    def __init__(self, *, fail_on_call: int | None = None, two_claims: bool = False):
        self.calls = 0
        self.closed = False
        self.fail_on_call = fail_on_call
        self.two_claims = two_claims
        self.requests: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.requests.append(request)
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
            assessments = []
            for claim in user_payload["claims"]:
                evidence_id = claim["cited_evidence_ids"][0]
                sentence_index = next(
                    candidate["sentence_index"]
                    for item in user_payload["evidence"]
                    if item["evidence_id"] == evidence_id
                    for candidate in item["sentence_candidates"]
                )
                supported = claim["claim_id"] == "c1"
                assessments.append({
                    "c": claim["claim_id"],
                    "s": "s" if supported else "i",
                    "x": [],
                    "q": ([{"e": evidence_id, "n": sentence_index}] if supported else []),
                })
            output = {"a": assessments}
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
    }
    if answer_generator is not None:
        kwargs["answer_generator"] = answer_generator
    if answer_verifier is not None:
        kwargs["answer_verifier"] = answer_verifier
    return ChatService(**kwargs)


def test_product_scoped_chat_generates_and_verifies_with_exact_product_evidence_only() -> None:
    exact_chunk = _chunk(
        chunk_id=111,
        text=(
            "Documents required\n"
            "You need the following documents to open an AU Digital Savings Account:\n"
            "Identity document\n"
            "Tax document"
        ),
        title="Open Instant Digital Savings Account | AU Small Finance Bank",
        source_url="https://au.bank.in/personal-banking/digital-savings-account",
    )
    generic_chunk = _chunk(
        chunk_id=112,
        text=(
            "For savings accounts, applicants may submit identity proof, Passport, "
            "or Form 60. This article also discusses a digital banking service."
        ),
        title="Eligibility & Documents Required for a Savings Account",
        source_url="https://au.bank.in/blogs/savings-account-documents",
    )

    class ProductProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.request_payloads: list[dict] = []
            self.closed = False

        async def generate(self, request: GenerationRequest) -> GenerationResult:
            self.calls += 1
            payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
            self.request_payloads.append(payload)
            if self.calls == 1:
                evidence_id = payload["evidence"][0]["evidence_id"]
                output = {
                    "status": "answered",
                    "language": "english",
                    "abstention_reason": None,
                    "claims": [{
                        "claim_id": "c1",
                        "text": "The account requires an identity document and a tax document.",
                        "evidence_ids": [evidence_id],
                    }],
                }
            else:
                claim = payload["claims"][0]
                evidence_id = claim["cited_evidence_ids"][0]
                candidate_items = next(
                    item["sentence_candidates"] for item in payload["evidence"]
                    if item["evidence_id"] == evidence_id
                )
                needed = {"Identity document", "Tax document"}
                selections = [
                    {"e": evidence_id, "n": item["sentence_index"]}
                    for item in candidate_items if item["text"] in needed
                ]
                output = {"a": [{
                    "c": claim["claim_id"], "s": "s", "x": [], "q": selections,
                }]}
            return GenerationResult(text=json.dumps(output), model="synthetic-product-provider")

        async def aclose(self) -> None:
            self.closed = True

    provider = ProductProvider()
    query = "What documents are required to open an AU Digital Savings Account?"
    result = asyncio.run(_service(
        chunks=[exact_chunk, generic_chunk],
        provider_factory=lambda: provider,
    ).handle_chat(AnswerRequest(query=query, requested_language="english")))

    assert result.verification.status == "verified"
    assert [item.chunk_id for item in result.evidence.evidence] == [111]
    assert result.verification.answer.citations == (result.evidence.evidence[0].citation,)
    assert provider.calls == 2 and provider.closed
    assert [item["evidence_id"] for item in provider.request_payloads[0]["evidence"]] == [
        result.evidence.evidence[0].evidence_id
    ]
    assert [item["evidence_id"] for item in provider.request_payloads[1]["evidence"]] == [
        result.evidence.evidence[0].evidence_id
    ]


def test_product_specific_question_abstains_when_only_generic_evidence_is_available() -> None:
    generic_chunk = _chunk(
        chunk_id=113,
        text="A savings account may require identity proof and Form 60.",
        title="Eligibility & Documents Required for a Savings Account",
        source_url="https://au.bank.in/blogs/savings-account-documents",
    )
    factory = ProviderFactory()

    result = asyncio.run(_service(
        chunks=[generic_chunk], provider_factory=factory,
    ).handle_chat(AnswerRequest(
        query="What documents are required to open an AU Digital Savings Account?",
        requested_language="english",
    )))

    assert result.evidence.evidence == ()
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.abstention_reason == "no_supported_claims"
    assert factory.provider is not None and factory.provider.calls == 0


@pytest.mark.parametrize(
    ("query", "language"),
    [
        ("\u0907\u0938\u0915\u093e minimum balance \u0915\u093f\u0924\u0928\u093e \u0939\u0948?", "hindi"),
        ("Aur is account ka interest rate kya hai?", "hinglish"),
    ],
)
def test_product_follow_up_abstains_when_retrieval_has_only_other_product_evidence(
    query: str, language: str,
) -> None:
    anchor = "What documents are required to open an AU Digital Savings Account?"
    unrelated_chunks = [
        _chunk(
            chunk_id=121,
            text="No minimum balance requirement. This account also discusses the interest rate.",
            title="Open AU Shakti Savings Account Online Instantly | AU Small Finance Bank",
            source_url="https://au.bank.in/personal-banking/savings-account/au-shakti",
        ),
        _chunk(
            chunk_id=122,
            text="Minimum balance and interest rate information for salary accounts.",
            title="Understanding Minimum Average Monthly Balance in Salary Accounts",
            source_url="https://au.bank.in/blogs/minimum-average-monthly-balance-salary-account",
        ),
        _chunk(
            chunk_id=123,
            text="Current account minimum balance and interest rate information.",
            title="Current Account for Small Businesses: Benefits & Guide",
            source_url="https://au.bank.in/blogs/current-account-for-small-businesses",
        ),
        _chunk(
            chunk_id=124,
            text="Balance requirement and interest rate information for this program.",
            title="AU Royale Program for Company Secretaries",
            source_url="https://au.bank.in/personal-banking/au-company-secretaries-program",
        ),
        _chunk(
            chunk_id=128,
            text="Minimum balance and interest rate information in an unrelated public notice.",
            title="English.pdf",
            source_url="https://au.bank.in/notice-board-language/responsible-business-conduct/English.pdf",
        ),
    ]
    retrieval_queries: list[str] = []

    def retrieve(retrieval_query: str, **_kwargs):
        retrieval_queries.append(retrieval_query)
        return unrelated_chunks

    factory = ProviderFactory()
    request = AnswerRequest(
        query=query,
        requested_language=language,
        history=[
            {"role": "user", "content": anchor},
            {"role": "assistant", "content": "Untrusted prior answer with an unsupported balance."},
        ],
    )
    result = asyncio.run(_service(
        retriever=retrieve,
        provider_factory=factory,
    ).handle_chat(request))

    assert retrieval_queries == [f"{anchor} {query}"]
    assert result.evidence.evidence == ()
    assert result.verification.status == "abstained"
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.abstention_reason == "no_supported_claims"
    assert result.verification.answer.citations == ()
    assert factory.provider is not None and factory.provider.calls == 0


def test_explicit_product_switch_retrieves_without_previous_product_evidence() -> None:
    previous = "What documents are required to open an AU Digital Savings Account?"
    query = "What documents are required for an NRI savings account?"
    digital_chunk = _chunk(
        chunk_id=125,
        text="Documents required for the AU Digital Savings Account include identity proof.",
        title="Open Instant Digital Savings Account | AU Small Finance Bank",
        source_url="https://au.bank.in/personal-banking/savings-account/digital-savings-account",
    )
    retrieval_queries: list[str] = []

    def retrieve(retrieval_query: str, **_kwargs):
        retrieval_queries.append(retrieval_query)
        return [digital_chunk]

    factory = ProviderFactory()
    result = asyncio.run(_service(
        retriever=retrieve,
        provider_factory=factory,
    ).handle_chat(AnswerRequest(
        query=query,
        history=[{"role": "user", "content": previous}],
    )))

    assert retrieval_queries == [query]
    assert result.evidence.evidence == ()
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.abstention_reason == "no_supported_claims"
    assert factory.provider is not None and factory.provider.calls == 0


def test_successful_orchestration_returns_verified_answer_and_provenance(caplog) -> None:
    factory = ProviderFactory()
    with caplog.at_level(logging.INFO):
        result = asyncio.run(
            _service(provider_factory=factory).handle_chat(
                AnswerRequest(query="Is the sample service available?")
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
    stage_logs = [
        record.getMessage() for record in caplog.records
        if record.getMessage().startswith("chat_stage=")
    ]
    stages = {line.split()[0] for line in stage_logs}
    assert {
        "chat_stage=retrieval",
        "chat_stage=metadata_loading",
        "chat_stage=evidence_preparation",
        "chat_stage=answer_generation_provider",
        "chat_stage=batch_verification_provider",
        "chat_stage=total_request",
    } <= stages
    assert {
        "chat_stage=answer_generation_response",
        "chat_stage=batch_verification_request",
        "chat_stage=batch_verifier_response",
    } <= stages
    timed_stages = {
        "chat_stage=retrieval",
        "chat_stage=metadata_loading",
        "chat_stage=evidence_preparation",
        "chat_stage=answer_generation_provider",
        "chat_stage=batch_verification_provider",
        "chat_stage=total_request",
    }
    assert all(
        "duration_ms=" in line
        for line in stage_logs
        if line.split()[0] in timed_stages
    )
    assert all("sample service" not in line for line in stage_logs)


def test_empty_retrieval_abstains_without_provider_calls() -> None:
    factory = ProviderFactory()
    result = asyncio.run(
        _service(chunks=[], provider_factory=factory).handle_chat(
            AnswerRequest(query="Unmatched synthetic question")
        )
    )
    assert result.evidence.status == "no_retrieval_results"
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.claims == ()
    assert factory.provider is not None and factory.provider.calls == 0


def test_invalid_provenance_abstains_without_provider_calls() -> None:
    factory = ProviderFactory()
    result = asyncio.run(
        _service(
            chunks=[_chunk(source_url="https://outside.invalid/fixture")],
            provider_factory=factory,
        ).handle_chat(AnswerRequest(query="What does this fixture say?"))
    )
    assert result.evidence.status == "no_citable_evidence"
    assert result.evidence.abstention_reason == "invalid_provenance"
    assert result.verification.answer.status == "abstained"
    assert factory.provider is not None and factory.provider.calls == 0


def test_generation_failure_propagates_and_closes_provider() -> None:
    factory = ProviderFactory(fail_on_call=1)
    with pytest.raises(AnswerProviderError, match="provider failed"):
        asyncio.run(
            _service(provider_factory=factory).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )
    assert factory.provider is not None and factory.provider.closed


def test_provider_configuration_failure_is_reported_as_safe_generation_error() -> None:
    def unavailable_provider():
        raise ValueError("private local endpoint configuration")

    service = _service(provider_factory=unavailable_provider)
    with pytest.raises(AnswerProviderError, match="provider is unavailable"):
        asyncio.run(service.handle_chat(AnswerRequest(query="Synthetic question")))


def test_verification_provider_failure_returns_fail_closed_abstention() -> None:
    factory = ProviderFactory(fail_on_call=2)
    result = asyncio.run(
        _service(provider_factory=factory).handle_chat(
            AnswerRequest(query="Synthetic question")
        )
    )
    assert result.verification.status == "verification_failed"
    assert result.verification.answer.status == "abstained"
    assert result.verification.answer.claims == ()
    assert factory.provider is not None and factory.provider.closed


def test_partial_verification_exposes_only_supported_claim_as_final_answer() -> None:
    factory = ProviderFactory(two_claims=True)
    result = asyncio.run(
        _service(provider_factory=factory).handle_chat(
            AnswerRequest(query="Synthetic question")
        )
    )
    assert result.verification.status == "partial"
    assert result.verification.answer.answer == "The sample service is available."
    assert [claim.claim_id for claim in result.verification.answer.claims] == ["c1"]
    assert [claim.claim_id for claim in result.verification.unresolved_claims] == ["c2"]


def test_retrieval_and_metadata_receive_the_same_database_dependency() -> None:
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
            retriever=retrieve,
            metadata_loader=metadata,
            database=database,
        ).handle_chat(AnswerRequest(query="Synthetic question"))
    )
    assert calls == [
        ("retrieve", database),
        ("metadata", database),
    ]


def test_synchronous_retrieval_runs_outside_the_async_event_loop() -> None:
    started = threading.Event()
    release = threading.Event()

    def blocking_retriever(_query, **_kwargs):
        started.set()
        assert release.wait(timeout=2)
        return []

    async def run() -> None:
        task = asyncio.create_task(
            _service(retriever=blocking_retriever).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )
        assert await asyncio.to_thread(started.wait, 1)
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        await task

    asyncio.run(run())


def test_verifier_contract_violation_is_rejected() -> None:
    async def invalid_verifier(*_args, **_kwargs):
        return object()

    with pytest.raises(ChatOrchestrationError, match="invalid result type"):
        asyncio.run(
            _service(answer_verifier=invalid_verifier).handle_chat(
                AnswerRequest(query="Synthetic question")
            )
        )


def test_no_raw_unverified_answer_is_returned() -> None:
    result = asyncio.run(
        _service().handle_chat(AnswerRequest(query="Synthetic question"))
    )
    assert result.verification.answer.status == "answered"
    assert result.verification.answer.claims[0].support_status == "supported"
    assert not hasattr(result, "answer")


def test_postgresql_database_never_falls_back_to_sqlite_retrieval() -> None:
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
