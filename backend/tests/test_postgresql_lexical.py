"""Opt-in PostgreSQL lexical integration tests.

Set DHARA_TEST_POSTGRES_URL to a dedicated disposable/test database whose name
contains "test". These tests never use DATABASE_URL and never clean or reset a
database; fixture rows are uniquely named and removed individually.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.database.runtime import DatabaseRuntime, DatabaseUnavailableError
from app.database.session import (
    create_db_engine,
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
import app.evidence.engine as evidence_engine
import app.evidence.source_metadata as source_metadata_module
from app.evidence.source_metadata import load_source_metadata
import app.ingestion.postgresql_publisher as publisher_module
from app.ingestion.postgresql_publisher import publish_sqlite_to_postgresql
from app.llm import GenerationRequest, GenerationResult
from app.models.chunks import DocumentChunk
from app.models.crawl import CrawlUrlState, CrawledDocument, DocumentPage
from app.retrieval.engine import (
    _postgresql_query_terms,
    search_chunks,
    search_chunks_postgresql_with_scores,
)
import app.retrieval.hybrid_engine as hybrid_engine
from app.retrieval.embeddings import EXPECTED_DIMENSION, MODEL_ID
from app.retrieval.hybrid_engine import HybridRetrievalError, search_chunks_hybrid
from app.retrieval.vector_backfill import backfill_embedding_vectors
import app.retrieval.vector_engine as vector_engine
from app.retrieval.vector_engine import search_chunks_by_vector
from app.schemas.answer import AnswerRequest
from app.schemas.retrieval import HybridRetrievedChunk
from app.services.chat import ChatService


_TEST_DATABASE_URL = os.environ.get("DHARA_TEST_POSTGRES_URL")
_REQUIRES_POSTGRES = pytest.mark.skipif(
    not _TEST_DATABASE_URL,
    reason="set DHARA_TEST_POSTGRES_URL to enable isolated PostgreSQL integration tests",
)


def test_postgresql_tokenizer_preserves_dependent_vowel_signs() -> None:
    assert _postgresql_query_terms("कृत्रिम परीक्षण") == ["कृत्रिम", "परीक्षण"]


def test_postgresql_tokenizer_preserves_devanagari_conjuncts_and_virama() -> None:
    assert _postgresql_query_terms("क्षेत्र बैंक") == ["क्षेत्र", "बैंक"]
    # ZWJ may occur after virama in valid conjunct spellings; retain it in-token.
    assert _postgresql_query_terms("क्\u200dषेत्र") == ["क्\u200dषेत्र"]


def test_postgresql_tokenizer_preserves_hinglish_order_and_deduplicates() -> None:
    assert _postgresql_query_terms("बैंक account खाते account") == [
        "बैंक",
        "account",
        "खाते",
    ]


def test_postgresql_tokenizer_keeps_existing_english_tokenization() -> None:
    assert _postgresql_query_terms("Alpha_beta alpha-beta 123 alpha") == [
        "Alpha",
        "beta",
        "alpha",
        "123",
    ]


@pytest.mark.parametrize(("query", "expected"), [
    (
        "What are the eligibility criteria for opening a savings account with AU Bank?",
        ["eligibility", "criteria", "opening", "savings", "account"],
    ),
    (
        "eligibility criteria opening savings account",
        ["eligibility", "criteria", "opening", "savings", "account"],
    ),
    (
        "eligibility savings account AU Bank",
        ["eligibility", "savings", "account"],
    ),
])
def test_postgresql_tokenizer_removes_english_filler_and_brand_terms(
    query: str, expected: list[str],
) -> None:
    assert _postgresql_query_terms(query) == expected


def test_postgresql_tokenizer_preserves_short_product_query() -> None:
    assert _postgresql_query_terms("savings account") == ["savings", "account"]


def test_postgresql_tokenizer_preserves_hindi_and_mixed_script_terms() -> None:
    assert _postgresql_query_terms("क्या savings account के लिए") == [
        "क्या", "savings", "account", "के", "लिए",
    ]


@pytest.mark.parametrize("query", ["", "the and with AU Bank"])
def test_postgresql_tokenizer_returns_no_terms_for_empty_or_stopword_only(query: str) -> None:
    assert _postgresql_query_terms(query) == []


def test_postgresql_search_binds_complete_hindi_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://fixture:never-print@example.invalid:5432/dhara_test"
    )
    captured: dict[str, object] = {}

    class EmptyResult:
        def mappings(self):
            return self

        def all(self):
            return []

    class FakeSession:
        def execute(self, statement, parameters):
            captured["sql"] = str(statement)
            captured["parameters"] = parameters
            return EmptyResult()

    @contextmanager
    def fake_session():
        yield FakeSession()

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: fake_session())
    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        assert search_chunks_postgresql_with_scores(
            "कृत्रिम परीक्षण", database=database
        ) == []
        assert captured["parameters"] == {
            "query": "कृत्रिम परीक्षण",
            "top_k": 5,
        }
        assert ":query" in captured["sql"]
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def database() -> DatabaseRuntime:
    """Upgrade and connect only to the explicitly named test database."""
    assert _TEST_DATABASE_URL is not None
    test_url = make_url(_TEST_DATABASE_URL)
    if test_url.get_backend_name() != "postgresql":
        pytest.fail("DHARA_TEST_POSTGRES_URL must use PostgreSQL")
    if "test" not in (test_url.database or "").lower():
        pytest.fail("DHARA_TEST_POSTGRES_URL database name must contain 'test'")

    configured_url = get_settings().database_url
    if configured_url:
        configured = make_url(configured_url)
        if (
            configured.host == test_url.host
            and configured.port == test_url.port
            and configured.database == test_url.database
        ):
            pytest.fail("DHARA_TEST_POSTGRES_URL must not point to the application database")

    engine = create_db_engine(_TEST_DATABASE_URL)
    if engine.dialect.name != "postgresql":
        engine.dispose()
        pytest.fail("PostgreSQL integration tests require a PostgreSQL engine")

    get_settings.cache_clear()
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
    try:
        try:
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            command.upgrade(config, "head")
        finally:
            if previous_database_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous_database_url
            get_settings.cache_clear()
        yield DatabaseRuntime(engine, create_session_factory(engine))
    finally:
        engine.dispose()


@_REQUIRES_POSTGRES
def test_postgresql_migration_installs_vector_column_trigger_and_gin_index(
    database: DatabaseRuntime,
) -> None:
    inspector = inspect(database.engine)
    columns = {column["name"]: column for column in inspector.get_columns("document_chunks")}
    assert columns["search_vector"]["nullable"] is False
    assert "tsvector" in str(columns["search_vector"]["type"]).lower()
    with database.engine.connect() as connection:
        index_definition = connection.exec_driver_sql(
            """SELECT indexdef FROM pg_indexes
               WHERE tablename = 'document_chunks'
                 AND indexname = 'ix_document_chunks_search_vector'"""
        ).scalar_one()
        trigger = connection.exec_driver_sql(
            """SELECT 1 FROM pg_trigger
               WHERE tgname = 'trg_document_chunks_search_vector_sync'
                 AND NOT tgisinternal"""
        ).scalar_one_or_none()
    assert "using gin" in index_definition.lower()
    assert trigger == 1


@_REQUIRES_POSTGRES
def test_postgresql_lexical_search_matches_ranks_and_preserves_provenance(
    database: DatabaseRuntime,
) -> None:
    marker = uuid4().hex
    normalized_url = f"https://fixture.invalid/postgresql-lexical/{marker}"
    now = datetime.now(UTC)
    matching_text = f"Synthetic fixture {marker} account reference evidence."
    content_hash = hashlib.sha256(matching_text.encode("utf-8")).hexdigest()
    document_id: int | None = None
    chunk_ids: list[int] = []
    hindi_chunk_id: int | None = None

    try:
        with database.transaction() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=normalized_url,
                    original_url=normalized_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="success",
                )
            )
            document = CrawledDocument(
                normalized_url=normalized_url,
                source_url=normalized_url,
                final_url=normalized_url,
                canonical_url=normalized_url,
                category="fixture",
                content_type="text/plain",
                title="Synthetic lexical fixture; not bank content",
                headings_json="[]",
                extracted_text=matching_text,
                extractor_used="test-fixture",
                word_count=7,
                content_sha256=content_hash,
                fetched_at=now,
            )
            session.add(document)
            session.flush()
            document_id = document.id
            fixture_texts = (
                matching_text,
                matching_text,
                f"कृत्रिम परीक्षण evidence {marker} संदर्भ जानकारी",
            )
            for chunk_index, text in enumerate(fixture_texts):
                chunk = DocumentChunk(
                    document_id=document.id,
                    chunk_index=chunk_index,
                    chunk_hash=hashlib.sha256(f"{marker}:{chunk_index}".encode()).hexdigest(),
                    text=text,
                    token_count=7,
                    char_count=len(text),
                    source_url=normalized_url,
                    canonical_url=normalized_url,
                    title="Synthetic lexical fixture; not bank content",
                    category="fixture",
                    content_sha256=content_hash,
                    fetched_at=now,
                )
                session.add(chunk)
                session.flush()
                if chunk_index < 2:
                    chunk_ids.append(chunk.id)
                else:
                    hindi_chunk_id = chunk.id

        query = f"Synthetic {marker} account reference"
        results = search_chunks_postgresql_with_scores(
            query, top_k=5, database=database
        )
        fixture_results = [result for result in results if result.document_id == document_id]
        assert [result.chunk_id for result in fixture_results] == chunk_ids
        assert fixture_results[0].ts_rank_cd_score == fixture_results[1].ts_rank_cd_score
        assert all(result.source_url == normalized_url for result in fixture_results)
        assert all(result.canonical_url == normalized_url for result in fixture_results)
        assert all(result.content_sha256 == content_hash for result in fixture_results)
        assert all(result.fetched_at.replace(tzinfo=UTC) == now for result in fixture_results)

        dispatched = search_chunks(query, top_k=5, database=database)
        assert [result.chunk_id for result in dispatched] == [
            result.chunk_id for result in fixture_results
        ]
        assert search_chunks_postgresql_with_scores(
            f"unmatchedtoken{marker}", database=database
        ) == []
        assert hindi_chunk_id is not None
        hindi_results = search_chunks_postgresql_with_scores(
            f"कृत्रिम परीक्षण {marker}", database=database
        )
        assert [result.chunk_id for result in hindi_results] == [hindi_chunk_id]
        hinglish_results = search_chunks_postgresql_with_scores(
            f"कृत्रिम evidence {marker}", database=database
        )
        assert [result.chunk_id for result in hinglish_results] == [hindi_chunk_id]
        assert search_chunks_postgresql_with_scores("!!!", database=database) == []
        assert search_chunks("", database=database) == []
    finally:
        if document_id is not None:
            with database.transaction() as session:
                document = session.get(CrawledDocument, document_id)
                if document is not None:
                    session.delete(document)
                url_state = session.get(CrawlUrlState, normalized_url)
                if url_state is not None:
                    session.delete(url_state)


def test_postgresql_lexical_retrieval_requires_an_explicit_database() -> None:
    with pytest.raises(DatabaseUnavailableError, match="explicit database runtime"):
        search_chunks_postgresql_with_scores("synthetic fixture", database=None)


def test_postgresql_lexical_database_errors_are_reported_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_db_engine(
        "postgresql+psycopg://fixture:never-print@example.invalid:5432/dhara_test"
    )

    @contextmanager
    def failed_session():
        raise OperationalError("SELECT", {}, RuntimeError("secret-password"))
        yield  # pragma: no cover - makes this a generator context manager

    monkeypatch.setattr(DatabaseRuntime, "session", lambda _self: failed_session())
    database = DatabaseRuntime(engine, create_session_factory(engine))
    try:
        with pytest.raises(DatabaseUnavailableError) as error:
            search_chunks_postgresql_with_scores("synthetic fixture", database=database)
        assert error.value.public_detail == "PostgreSQL lexical retrieval could not complete."
        assert "secret-password" not in str(error.value)
    finally:
        engine.dispose()


@_REQUIRES_POSTGRES
def test_postgresql_runtime_transaction_rolls_back_failed_fixture_write(
    database: DatabaseRuntime,
) -> None:
    normalized_url = f"https://fixture.invalid/rollback/{uuid4().hex}"
    with pytest.raises(RuntimeError, match="synthetic rollback"):
        with database.transaction() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=normalized_url,
                    original_url=normalized_url,
                    category="fixture",
                    sitemap_source="synthetic-test-fixture",
                    status="pending",
                )
            )
            session.flush()
            raise RuntimeError("synthetic rollback")

    with database.session() as session:
        assert session.get(CrawlUrlState, normalized_url) is None


class _HybridQueryEmbedder:
    model_id = MODEL_ID
    dimension = EXPECTED_DIMENSION

    def __init__(self, vector: list[float] | None) -> None:
        self.vector = vector

    def embed_query(self, _query: str) -> list[float] | None:
        return self.vector


def _hybrid_vector(first: float = 1.0) -> list[float]:
    return [first, *([0.0] * (EXPECTED_DIMENSION - 1))]


def _create_hybrid_fixture(database: DatabaseRuntime, marker: str) -> tuple[str, int, list[int]]:
    normalized_url = f"https://fixture.invalid/postgresql-hybrid/{marker}"
    now = datetime.now(UTC)
    content_hash = hashlib.sha256(marker.encode("utf-8")).hexdigest()
    chunk_ids: list[int] = []
    with database.transaction() as session:
        session.add(
            CrawlUrlState(
                normalized_url=normalized_url,
                original_url=normalized_url,
                category="fixture",
                sitemap_source="synthetic-test-fixture",
                status="success",
            )
        )
        document = CrawledDocument(
            normalized_url=normalized_url,
            source_url=normalized_url,
            final_url=normalized_url,
            canonical_url=normalized_url,
            category="fixture",
            content_type="text/plain",
            title="Synthetic hybrid fixture; not bank content",
            headings_json="[]",
            extracted_text="Synthetic hybrid fixture text only.",
            extractor_used="test-fixture",
            word_count=6,
            content_sha256=content_hash,
            fetched_at=now,
        )
        session.add(document)
        session.flush()
        entries = [
            (f"fixturelex {marker} overlap", _hybrid_vector()),
            (f"fixturelex {marker} lexical-only", None),
            ("vector-only synthetic content", _hybrid_vector()),
            (f"fixturelex {marker} lexical-other", None),
        ]
        for index, (text, vector) in enumerate(entries):
            chunk = DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                chunk_hash=hashlib.sha256(f"{marker}:{index}".encode()).hexdigest(),
                text=text,
                token_count=len(text.split()),
                char_count=len(text),
                source_url=normalized_url,
                canonical_url=normalized_url,
                title="Synthetic hybrid fixture; not bank content",
                category="fixture",
                section_heading="Synthetic fixture section",
                page_number=None,
                content_sha256=content_hash,
                fetched_at=now,
                embedding_model=MODEL_ID if vector is not None else None,
                embedding_dim=EXPECTED_DIMENSION if vector is not None else None,
                embedding_vector=vector,
            )
            session.add(chunk)
            session.flush()
            chunk_ids.append(chunk.id)
        document_id = document.id
    return normalized_url, document_id, chunk_ids


def _remove_hybrid_fixture(
    database: DatabaseRuntime, normalized_url: str, document_id: int
) -> None:
    with database.transaction() as session:
        document = session.get(CrawledDocument, document_id)
        if document is not None:
            session.delete(document)
        url_state = session.get(CrawlUrlState, normalized_url)
        if url_state is not None:
            session.delete(url_state)


class _DeterministicChatProvider:
    def __init__(self, claim_text: str) -> None:
        self.claim_text = claim_text
        self.calls = 0
        self.closed = False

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
                    "claim_id": "synthetic-claim",
                    "text": self.claim_text,
                    "evidence_ids": [evidence_id],
                }],
            }
        else:
            claim = payload["claims"][0]
            evidence_id = claim["cited_evidence_ids"][0]
            sentence_index = next(
                candidate["sentence_index"]
                for item in payload["evidence"]
                if item["evidence_id"] == evidence_id
                for candidate in item["sentence_candidates"]
            )
            response = {"assessments": [{
                "claim_id": claim["claim_id"],
                "status": "supported",
                "explanation": "Deterministic synthetic test assessment.",
                "supporting_evidence_ids": [evidence_id],
                "contradicting_evidence_ids": [],
                "supporting_quotes": [{
                    "evidence_id": evidence_id,
                    "sentence_index": sentence_index,
                }],
            }]}
        return GenerationResult(
            text=json.dumps(response),
            model="synthetic-postgresql-test-provider",
        )

    async def aclose(self) -> None:
        self.closed = True


def _install_sqlite_fallback_sentinels(
    monkeypatch: pytest.MonkeyPatch,
) -> list[str]:
    invoked: list[str] = []

    def forbidden(name: str):
        def fail(*_args, **_kwargs):
            invoked.append(name)
            raise AssertionError(f"SQLite fallback was invoked: {name}")

        return fail

    monkeypatch.setattr(
        hybrid_engine,
        "search_chunks_with_scores",
        forbidden("hybrid_engine.search_chunks_with_scores"),
    )
    monkeypatch.setattr(
        vector_engine,
        "create_sqlite_engine",
        forbidden("vector_engine.create_sqlite_engine"),
    )
    monkeypatch.setattr(
        source_metadata_module.sqlite3,
        "connect",
        forbidden("source_metadata.sqlite3.connect"),
    )
    return invoked


@_REQUIRES_POSTGRES
def test_postgresql_hybrid_fuses_real_retrievers_and_preserves_contract(
    database: DatabaseRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = uuid4().hex
    normalized_url, document_id, ids = _create_hybrid_fixture(database, marker)
    configured = type(
        "ConfiguredEmbedding",
        (),
        {"planned_embedding_model": MODEL_ID, "planned_embedding_dim": EXPECTED_DIMENSION},
    )()
    monkeypatch.setattr(hybrid_engine, "get_settings", lambda: configured)
    lexical_limits: list[int] = []
    vector_limits: list[int] = []

    def lexical(query: str, *, top_k: int, database: DatabaseRuntime):
        lexical_limits.append(top_k)
        results = search_chunks_postgresql_with_scores(
            query, top_k=top_k, database=database
        )
        return [*results, results[0]] if results else results

    def vector(query: str, *, top_k: int, database: DatabaseRuntime, embedder):
        vector_limits.append(top_k)
        results = search_chunks_by_vector(
            query, top_k=top_k, database=database, embedder=embedder
        )
        return [*results, results[0]] if results else results

    try:
        query = f"fixturelex {marker}"
        results = search_chunks_hybrid(
            query,
            top_k=5,
            rrf_k=60,
            database=database,
            bm25_retriever=lexical,
            vector_retriever=vector,
            embedder=_HybridQueryEmbedder(_hybrid_vector()),
        )

        assert [item.chunk_id for item in results] == ids
        assert all(isinstance(item, HybridRetrievedChunk) for item in results)
        overlap, lexical_only, vector_only, lexical_other = results
        assert (overlap.bm25_rank, overlap.vector_rank) == (1, 1)
        assert overlap.rrf_score == pytest.approx(2 / 61)
        assert lexical_only.bm25_rank == 2 and lexical_only.vector_rank is None
        assert lexical_only.bm25_score is None
        assert lexical_only.rrf_score == pytest.approx(1 / 62)
        assert vector_only.bm25_rank is None and vector_only.vector_rank == 2
        assert vector_only.rrf_score == pytest.approx(1 / 62)
        assert lexical_other.bm25_rank == 3 and lexical_other.vector_rank is None
        assert lexical_other.rrf_score == pytest.approx(1 / 63)
        assert len({item.chunk_id for item in results}) == len(results)
        assert all(item.document_id == document_id for item in results)
        assert all(item.source_url == normalized_url for item in results)
        assert all(item.canonical_url == normalized_url for item in results)
        assert all(item.content_sha256 == hashlib.sha256(marker.encode()).hexdigest() for item in results)
        assert lexical_limits == [5] and vector_limits == [5]

        limited = search_chunks_hybrid(
            query,
            top_k=2,
            database=database,
            bm25_retriever=lexical,
            vector_retriever=vector,
            embedder=_HybridQueryEmbedder(_hybrid_vector()),
        )
        assert [item.chunk_id for item in limited] == ids[:2]
        assert lexical_limits[-1] == vector_limits[-1] == 2
        assert len(limited) == 2

        lexical_only_results = search_chunks_hybrid(
            query,
            database=database,
            embedder=_HybridQueryEmbedder(None),
        )
        assert lexical_only_results
        assert all(item.vector_rank is None for item in lexical_only_results)

        vector_only_results = search_chunks_hybrid(
            f"unmatched {marker}",
            database=database,
            embedder=_HybridQueryEmbedder(_hybrid_vector()),
        )
        fixture_vector_only = [
            item for item in vector_only_results if item.document_id == document_id
        ]
        assert fixture_vector_only
        assert all(item.bm25_rank is None for item in fixture_vector_only)

        assert search_chunks_hybrid(
            f"unmatched {marker}",
            database=database,
            embedder=_HybridQueryEmbedder(None),
        ) == []
    finally:
        _remove_hybrid_fixture(database, normalized_url, document_id)


@_REQUIRES_POSTGRES
def test_postgresql_chat_service_uses_real_retrieval_and_metadata(
    database: DatabaseRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = uuid4().hex
    normalized_url, document_id, chunk_ids = _create_hybrid_fixture(database, marker)

    try:
        settings = Settings(
            _env_file=None,
            crawler_allowed_hosts=("fixture.invalid",),
            planned_embedding_model=MODEL_ID,
            planned_embedding_dim=EXPECTED_DIMENSION,
        )
        monkeypatch.setattr(hybrid_engine, "get_settings", lambda: settings)
        monkeypatch.setattr(evidence_engine, "get_settings", lambda: settings)
        sqlite_fallbacks = _install_sqlite_fallback_sentinels(monkeypatch)

        calls: list[tuple[str, DatabaseRuntime]] = []
        embedder = _HybridQueryEmbedder(_hybrid_vector())
        provider = _DeterministicChatProvider(f"fixturelex {marker} overlap")

        def retrieve(query: str, *, top_k: int, database: DatabaseRuntime):
            calls.append(("retrieve", database))
            return search_chunks_hybrid(
                query,
                top_k=top_k,
                database=database,
                embedder=embedder,
            )

        def metadata_loader(document_ids, *, database: DatabaseRuntime):
            calls.append(("metadata", database))
            return load_source_metadata(document_ids, database=database)

        service = ChatService(
            database=database,
            provider_factory=lambda: provider,
            retriever=retrieve,
            metadata_loader=metadata_loader,
        )
        response = asyncio.run(
            service.handle_chat(
                AnswerRequest(
                    query=f"fixturelex {marker}",
                    requested_language="english",
                )
            )
        )

        assert database.dialect == "postgresql"
        assert response.verification.status == "verified"
        assert response.verification.answer.status == "answered"
        assert response.evidence.status == "prepared"
        assert response.evidence.citations
        assert response.evidence.evidence
        assert response.evidence.evidence[0].document_id == document_id
        assert response.evidence.evidence[0].chunk_id in chunk_ids
        assert response.evidence.evidence[0].source_url == normalized_url
        assert response.evidence.evidence[0].canonical_url == normalized_url
        assert response.evidence.evidence[0].text == f"fixturelex {marker} overlap"
        assert response.evidence.citations[0].url == normalized_url
        assert provider.calls == 2
        assert provider.closed
        assert [name for name, _ in calls] == ["retrieve", "metadata"]
        assert calls[0][1] is database
        assert calls[1][1] is database
        assert sqlite_fallbacks == []
    finally:
        _remove_hybrid_fixture(database, normalized_url, document_id)


@_REQUIRES_POSTGRES
def test_sqlite_publish_backfill_hybrid_chat_e2e(
    database: DatabaseRuntime,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = uuid4().hex
    normalized_url = f"https://fixture.invalid/sqlite-publish-e2e/{marker}"
    sqlite_path = tmp_path / f"dhara-publish-e2e-{marker}.sqlite3"
    fetched_at = datetime.now(UTC)
    fixture_text = (
        f"fixturelex {marker}: Synthetic indexed fixture; "
        "the sample service is available."
    )
    content_hash = hashlib.sha256(fixture_text.encode("utf-8")).hexdigest()
    vector_json = json.dumps(_hybrid_vector(), separators=(",", ":"))
    sqlite_engine = create_sqlite_engine(sqlite_path)
    published_document_id: int | None = None

    try:
        init_db(sqlite_engine)
        sqlite_factory = create_session_factory(sqlite_engine)
        with sqlite_factory.begin() as session:
            session.add(
                CrawlUrlState(
                    normalized_url=normalized_url,
                    original_url=normalized_url,
                    category="pdf",
                    sitemap_source="synthetic-test-fixture",
                    lastmod="2026-12-15T00:00:00Z",
                    status="success",
                    final_url=f"{normalized_url}.pdf",
                    canonical_url=normalized_url,
                    content_type="application/pdf",
                    content_sha256=content_hash,
                    fetched_at=fetched_at,
                )
            )
            document = CrawledDocument(
                normalized_url=normalized_url,
                source_url=normalized_url,
                final_url=f"{normalized_url}.pdf",
                canonical_url=normalized_url,
                category="pdf",
                content_type="application/pdf",
                title="Synthetic SQLite publisher fixture; not bank content",
                headings_json="[]",
                published_at="2026-12-01",
                extracted_text=fixture_text,
                extractor_used="synthetic-test-fixture",
                word_count=len(fixture_text.split()),
                page_count=1,
                content_sha256=content_hash,
                fetched_at=fetched_at,
                pages=[
                    DocumentPage(
                        page_number=1,
                        text=fixture_text,
                    )
                ],
            )
            session.add(document)
            session.flush()
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    chunk_index=0,
                    chunk_hash=hashlib.sha256(
                        f"{marker}:chunk:0".encode("utf-8")
                    ).hexdigest(),
                    text=fixture_text,
                    token_count=len(fixture_text.split()),
                    char_count=len(fixture_text),
                    source_url=normalized_url,
                    canonical_url=normalized_url,
                    title="Synthetic SQLite publisher fixture; not bank content",
                    category="pdf",
                    section_heading="Synthetic fixture statement",
                    page_number=1,
                    content_sha256=content_hash,
                    fetched_at=fetched_at,
                    embedding_model=MODEL_ID,
                    embedding_dim=EXPECTED_DIMENSION,
                    embedding_json=vector_json,
                )
            )
        sqlite_engine.dispose()

        retrieval_settings = Settings(
            _env_file=None,
            crawler_allowed_hosts=("fixture.invalid",),
            planned_embedding_model=MODEL_ID,
            planned_embedding_dim=EXPECTED_DIMENSION,
        )
        # A publisher model mismatch deliberately exercises the supported
        # JSON-to-pgvector backfill path without changing production behavior.
        publisher_settings = Settings(
            _env_file=None,
            planned_embedding_model="fixture/other-publisher-model",
            planned_embedding_dim=EXPECTED_DIMENSION,
        )
        monkeypatch.setattr(
            publisher_module, "get_settings", lambda: publisher_settings
        )
        monkeypatch.setattr(
            hybrid_engine, "get_settings", lambda: retrieval_settings
        )
        monkeypatch.setattr(
            evidence_engine, "get_settings", lambda: retrieval_settings
        )

        publish_summary = publish_sqlite_to_postgresql(sqlite_path, database)
        with database.session() as session:
            published_document = session.scalar(
                select(CrawledDocument).where(
                    CrawledDocument.normalized_url == normalized_url
                )
            )
            assert published_document is not None
            published_document_id = published_document.id
            published_chunk = session.scalar(
                select(DocumentChunk).where(
                    DocumentChunk.document_id == published_document.id,
                    DocumentChunk.chunk_index == 0,
                )
            )
            assert published_chunk is not None
            assert published_chunk.embedding_model == MODEL_ID
            assert published_chunk.embedding_dim == EXPECTED_DIMENSION
            assert published_chunk.embedding_json == vector_json
            assert published_chunk.embedding_vector is None
            assert published_chunk.source_url == normalized_url
            assert published_chunk.canonical_url == normalized_url
            assert published_chunk.page_number == 1
            assert published_chunk.content_sha256 == content_hash
            published_chunk_id = published_chunk.id

        assert publish_summary.documents_inserted == 1
        assert publish_summary.chunks_inserted == 1

        # Backfill scans all null-vector chunks, so do not run it if another
        # eligible model/dimension row could be modified in this test database.
        with database.session() as session:
            other_candidates = session.scalars(
                select(DocumentChunk.id).where(
                    DocumentChunk.id != published_chunk_id,
                    DocumentChunk.embedding_vector.is_(None),
                    DocumentChunk.embedding_model == MODEL_ID,
                    DocumentChunk.embedding_dim == EXPECTED_DIMENSION,
                )
            ).all()
        if other_candidates:
            pytest.skip(
                "Vector backfill scans globally; unrelated eligible chunks exist."
            )

        backfill_summary = backfill_embedding_vectors(
            database,
            batch_size=100,
            expected_model=MODEL_ID,
            expected_dimension=EXPECTED_DIMENSION,
        )
        assert backfill_summary.updated == 1
        with database.session() as session:
            backfilled_chunk = session.get(DocumentChunk, published_chunk_id)
            assert backfilled_chunk is not None
            assert backfilled_chunk.embedding_vector == pytest.approx(
                _hybrid_vector()
            )

        sqlite_fallbacks = _install_sqlite_fallback_sentinels(monkeypatch)
        embedder = _HybridQueryEmbedder(_hybrid_vector())
        query = f"fixturelex {marker} available"

        lexical_results = search_chunks_postgresql_with_scores(
            query,
            top_k=5,
            database=database,
        )
        lexical_fixture = [
            result for result in lexical_results
            if result.chunk_id == published_chunk_id
        ]
        assert len(lexical_fixture) == 1
        assert lexical_fixture[0].document_id == published_document_id
        assert lexical_fixture[0].source_url == normalized_url
        assert lexical_fixture[0].page_number == 1

        vector_results = search_chunks_by_vector(
            query,
            top_k=100,
            embedder=embedder,
            database=database,
        )
        vector_fixture = [
            result for result in vector_results
            if result.chunk_id == published_chunk_id
        ]
        assert len(vector_fixture) == 1
        assert vector_fixture[0].similarity_score == pytest.approx(1.0)
        assert vector_fixture[0].content_sha256 == content_hash

        hybrid_results = search_chunks_hybrid(
            query,
            top_k=100,
            database=database,
            embedder=embedder,
        )
        hybrid_fixture = [
            result for result in hybrid_results
            if result.chunk_id == published_chunk_id
        ]
        assert len(hybrid_fixture) == 1
        assert hybrid_fixture[0].bm25_rank == 1
        assert hybrid_fixture[0].vector_rank is not None
        assert hybrid_fixture[0].rrf_score > 0

        provider = _DeterministicChatProvider(
            "The sample service is available."
        )

        def retrieve(query_text: str, *, top_k: int, database: DatabaseRuntime):
            return search_chunks_hybrid(
                query_text,
                top_k=top_k,
                database=database,
                embedder=embedder,
            )

        service = ChatService(
            database=database,
            provider_factory=lambda: provider,
            retriever=retrieve,
            metadata_loader=load_source_metadata,
        )
        response = asyncio.run(
            service.handle_chat(
                AnswerRequest(
                    query=query,
                    requested_language="english",
                )
            )
        )

        assert response.verification.status == "verified"
        assert response.verification.answer.status == "answered"
        assert response.evidence.status == "prepared"
        assert response.evidence.evidence[0].document_id == published_document_id
        assert response.evidence.evidence[0].chunk_id == published_chunk_id
        assert response.evidence.evidence[0].source_url == normalized_url
        assert response.evidence.evidence[0].canonical_url == normalized_url
        assert response.evidence.evidence[0].page_number == 1
        assert response.evidence.evidence[0].content_sha256 == content_hash
        assert response.evidence.citations[0].url == normalized_url
        assert response.verification.answer.claims[0].citation_ids == (
            response.evidence.citations[0].citation_id,
        )
        assert provider.calls == 2
        assert provider.closed
        assert sqlite_fallbacks == []
    finally:
        sqlite_engine.dispose()
        with database.session() as session:
            document_id = session.scalar(
                select(CrawledDocument.id).where(
                    CrawledDocument.normalized_url == normalized_url
                )
            )
        if document_id is not None:
            _remove_hybrid_fixture(database, normalized_url, document_id)
        else:
            with database.transaction() as session:
                state = session.get(CrawlUrlState, normalized_url)
                if state is not None:
                    session.delete(state)
        sqlite_path.unlink(missing_ok=True)
        sqlite_path.with_name(f"{sqlite_path.name}-wal").unlink(missing_ok=True)
        sqlite_path.with_name(f"{sqlite_path.name}-shm").unlink(missing_ok=True)


@_REQUIRES_POSTGRES
def test_postgresql_chat_service_abstains_on_empty_retrieval(
    database: DatabaseRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = uuid4().hex
    normalized_url, document_id, _chunk_ids = _create_hybrid_fixture(database, marker)

    try:
        settings = Settings(
            _env_file=None,
            crawler_allowed_hosts=("fixture.invalid",),
            planned_embedding_model=MODEL_ID,
            planned_embedding_dim=EXPECTED_DIMENSION,
        )
        monkeypatch.setattr(hybrid_engine, "get_settings", lambda: settings)
        monkeypatch.setattr(evidence_engine, "get_settings", lambda: settings)
        sqlite_fallbacks = _install_sqlite_fallback_sentinels(monkeypatch)

        calls: list[tuple[str, DatabaseRuntime]] = []
        provider = _DeterministicChatProvider("No evidence should be generated.")

        def retrieve(query: str, *, top_k: int, database: DatabaseRuntime):
            calls.append(("retrieve", database))
            return search_chunks_hybrid(
                query,
                top_k=top_k,
                database=database,
                embedder=_HybridQueryEmbedder(None),
            )

        def metadata_loader(document_ids, *, database: DatabaseRuntime):
            calls.append(("metadata", database))
            return load_source_metadata(document_ids, database=database)

        service = ChatService(
            database=database,
            provider_factory=lambda: provider,
            retriever=retrieve,
            metadata_loader=metadata_loader,
        )
        response = asyncio.run(
            service.handle_chat(
                AnswerRequest(
                    query=f"dharaempty{uuid4().hex}",
                    requested_language="english",
                )
            )
        )

        assert database.dialect == "postgresql"
        assert response.verification.status == "abstained"
        assert response.verification.answer.status == "abstained"
        assert response.evidence.status == "no_retrieval_results"
        assert response.evidence.evidence == ()
        assert response.evidence.citations == ()
        assert provider.calls == 0
        assert provider.closed
        assert [name for name, _ in calls] == ["retrieve", "metadata"]
        assert calls[0][1] is database
        assert calls[1][1] is database
        assert sqlite_fallbacks == []
    finally:
        _remove_hybrid_fixture(database, normalized_url, document_id)


@_REQUIRES_POSTGRES
@pytest.mark.parametrize("failed_retriever", ["lexical", "vector"])
def test_postgresql_hybrid_failures_are_wrapped_without_sqlite_fallback(
    database: DatabaseRuntime,
    monkeypatch: pytest.MonkeyPatch,
    failed_retriever: str,
) -> None:
    configured = type(
        "ConfiguredEmbedding",
        (),
        {"planned_embedding_model": MODEL_ID, "planned_embedding_dim": EXPECTED_DIMENSION},
    )()
    monkeypatch.setattr(hybrid_engine, "get_settings", lambda: configured)
    fallback_called = False

    def forbidden_sqlite(*_args, **_kwargs):
        nonlocal fallback_called
        fallback_called = True
        raise AssertionError("SQLite retrieval must not be used for PostgreSQL")

    monkeypatch.setattr(hybrid_engine, "search_chunks_with_scores", forbidden_sqlite)
    if failed_retriever == "lexical":
        def fail_lexical(*_args, **_kwargs):
            raise DatabaseUnavailableError("synthetic PostgreSQL lexical failure")

        monkeypatch.setattr(hybrid_engine, "search_chunks_postgresql_with_scores", fail_lexical)
        expected_name = "Lexical"
    else:
        monkeypatch.setattr(
            hybrid_engine,
            "search_chunks_postgresql_with_scores",
            lambda *_args, **_kwargs: [],
        )

        def fail_vector(*_args, **_kwargs):
            raise DatabaseUnavailableError("synthetic PostgreSQL vector failure")

        monkeypatch.setattr(hybrid_engine, "search_chunks_by_vector", fail_vector)
        expected_name = "Vector"

    with pytest.raises(HybridRetrievalError) as error:
        search_chunks_hybrid(
            "synthetic failure query",
            database=database,
            embedder=_HybridQueryEmbedder(_hybrid_vector()),
        )
    assert error.value.retriever == expected_name
    assert fallback_called is False
