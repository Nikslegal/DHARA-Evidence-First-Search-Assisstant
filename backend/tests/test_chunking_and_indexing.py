"""Offline tests for evidence-preserving chunking and transactional indexing."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import pytest
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import (  # noqa: E402
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.ingestion.chunker import chunk_document  # noqa: E402
from app.ingestion.indexer import parse_args as parse_indexer_args  # noqa: E402
from app.ingestion.indexer import run_indexing_pipeline  # noqa: E402
from app.models.chunks import DocumentChunk  # noqa: E402
from app.models.crawl import CrawlUrlState, CrawledDocument, DocumentPage  # noqa: E402


_FIXTURE_ONLY = "Synthetic fixture text for tests; it is not bank content."


class FakePassageEmbedder:
    model_id = "intfloat/multilingual-e5-small"
    dimension = 384

    def __init__(self, model_id: str | None = None) -> None:
        if model_id is not None:
            self.model_id = model_id
        self.encoded_texts: list[str] = []

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        self.encoded_texts.extend(passages)
        vectors = []
        for passage in passages:
            vector = [0.0] * self.dimension
            vector[0] = 1.0
            vector[1] = float((sum(passage.encode("utf-8")) % 100) + 1)
            norm = (vector[0] ** 2 + vector[1] ** 2) ** 0.5
            vectors.append([value / norm for value in vector])
        return vectors


@pytest.fixture
def fake_embedder() -> FakePassageEmbedder:
    return FakePassageEmbedder()


def _create_document(
    session,
    *,
    url: str,
    category: str,
    text: str,
    headings: list[dict[str, str]] | None = None,
    pages: list[tuple[int, str]] | None = None,
) -> CrawledDocument:
    now = datetime.now(timezone.utc)
    session.add(
        CrawlUrlState(
            normalized_url=url,
            original_url=url,
            category=category,
            sitemap_source="fixture",
            status="success",
        )
    )
    document = CrawledDocument(
        normalized_url=url,
        source_url=url,
        final_url=url,
        canonical_url=url,
        category=category,
        content_type="application/pdf" if category == "pdf" else "text/html",
        title="Test fixture document",
        headings_json=json.dumps(headings or []),
        extracted_text=text,
        extractor_used="test_fixture",
        word_count=len(text.split()),
        page_count=len(pages) if pages else None,
        content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        fetched_at=now,
    )
    document.pages = [
        DocumentPage(page_number=page_number, text=page_text)
        for page_number, page_text in (pages or [])
    ]
    session.add(document)
    session.flush()
    return document


def test_html_and_blog_chunks_keep_headings_metadata_and_overlap(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "chunks.db")
    init_db(engine)
    session_factory = create_session_factory(engine)

    text = (
        "Overview\n"
        f"{_FIXTURE_ONLY} one two three four five six seven eight nine ten.\n\n"
        "Details\n"
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu."
    )
    with session_factory.begin() as session:
        html_document = _create_document(
            session,
            url="https://fixture.invalid/html",
            category="html",
            text=text,
            headings=[
                {"level": "h1", "text": "Overview"},
                {"level": "h2", "text": "Details"},
            ],
        )
        blog_document = _create_document(
            session,
            url="https://fixture.invalid/blog",
            category="blog",
            text=text,
            headings=[{"level": "h1", "text": "Overview"}],
        )

        html_chunks = chunk_document(
            html_document,
            target_tokens=7,
            max_tokens=8,
            overlap_tokens=2,
        )
        blog_chunks = chunk_document(blog_document, target_tokens=7, max_tokens=8, overlap_tokens=2)

    assert {chunk.section_heading for chunk in html_chunks} == {"Overview", "Details"}
    assert all(chunk.category == "html" for chunk in html_chunks)
    assert all(chunk.category == "blog" for chunk in blog_chunks)
    assert all(chunk.source_url == "https://fixture.invalid/html" for chunk in html_chunks)
    assert all(chunk.canonical_url == "https://fixture.invalid/html" for chunk in html_chunks)
    assert all(chunk.title == "Test fixture document" for chunk in html_chunks)
    assert all(chunk.content_sha256 == html_chunks[0].content_sha256 for chunk in html_chunks)
    assert all(chunk.fetched_at.tzinfo is not None for chunk in html_chunks)
    assert all(chunk.token_count <= 8 for chunk in html_chunks)

    details_chunks = [chunk for chunk in html_chunks if chunk.section_heading == "Details"]
    assert len(details_chunks) > 1
    assert set(details_chunks[0].text.split()[-2:]) & set(details_chunks[1].text.split()[:2])
    engine.dispose()


def test_table_rows_keep_labels_and_numeric_values_together(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "tables.db")
    init_db(engine)
    session_factory = create_session_factory(engine)

    table_text = (
        "Test fixture table; not bank data.\n"
        "Item | Value\n"
        "Fixture label A | 123 units\n"
        "Fixture label B | 456 units"
    )
    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/table",
            category="html",
            text=table_text,
            headings=[{"level": "h2", "text": "Fixture table"}],
        )
        chunks = chunk_document(
            document,
            target_tokens=6,
            max_tokens=8,
            overlap_tokens=2,
        )

    combined = "\n".join(chunk.text for chunk in chunks)
    assert "Fixture label A | 123 units" in combined
    assert "Fixture label B | 456 units" in combined
    assert any("Item | Value" in chunk.text for chunk in chunks)
    assert all(chunk.token_count <= 8 for chunk in chunks)
    engine.dispose()


def test_pdf_chunks_retain_one_based_page_numbers_and_provenance(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "pdf.db")
    init_db(engine)
    session_factory = create_session_factory(engine)

    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/document.pdf",
            category="pdf",
            text="[Page 1]\nfirst page fixture text\n\n[Page 2]\nsecond page fixture text",
            pages=[
                (1, "first page fixture text"),
                (2, "second page fixture text"),
            ],
        )
        chunks = chunk_document(document, target_tokens=20, max_tokens=24, overlap_tokens=3)

    assert {chunk.page_number for chunk in chunks} == {1, 2}
    assert all(chunk.section_heading is None for chunk in chunks)
    assert all(chunk.category == "pdf" for chunk in chunks)
    assert {chunk.text for chunk in chunks} == {
        "first page fixture text",
        "second page fixture text",
    }
    engine.dispose()


def test_indexing_is_idempotent_and_replaces_changed_content(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "indexing.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)

    original_text = f"{_FIXTURE_ONLY} original version with several distinct words."
    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/reindex",
            category="html",
            text=original_text,
        )
        document_id = document.id
    engine.dispose()

    first = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=6,
        chunk_max_tokens=8,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
    )
    first_chunks = _load_chunks(db_path, document_id)
    first_chunk_ids = [chunk.id for chunk in first_chunks]
    second = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=6,
        chunk_max_tokens=8,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
    )

    assert first.documents_indexed == 1
    assert first.chunks_created > 0
    assert second.documents_indexed == 0
    assert second.documents_reindexed == 0
    assert second.documents_skipped_unchanged == 1
    assert second.chunks_created == 0
    assert [chunk.id for chunk in _load_chunks(db_path, document_id)] == first_chunk_ids
    assert len(fake_embedder.encoded_texts) == first.chunks_created
    calls_before_content_change = len(fake_embedder.encoded_texts)

    changed_text = f"{_FIXTURE_ONLY} replacement version with updated fixture wording."
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        document = session.get(CrawledDocument, document_id)
        assert document is not None
        document.extracted_text = changed_text
        document.word_count = len(changed_text.split())
        document.content_sha256 = hashlib.sha256(changed_text.encode("utf-8")).hexdigest()
    engine.dispose()

    changed = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=6,
        chunk_max_tokens=8,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
    )
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()

    assert changed.documents_reindexed == 1
    assert changed.chunks_deleted == first.chunks_created
    assert all("original version" not in chunk.text for chunk in chunks)
    assert any("replacement version" in chunk.text for chunk in chunks)
    assert all(
        chunk.content_sha256
        == hashlib.sha256(changed_text.encode("utf-8")).hexdigest()
        for chunk in chunks
    )
    assert all(chunk.embedding_model == fake_embedder.model_id for chunk in chunks)
    assert all(chunk.embedding_dim == 384 and chunk.embedding_json for chunk in chunks)
    assert all(len(json.loads(chunk.embedding_json)) == 384 for chunk in chunks)
    assert len(fake_embedder.encoded_texts) > calls_before_content_change
    engine.dispose()


def test_excluded_urls_match_source_and_canonical_without_indexing_documents(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "exclude-new.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        source_match = _create_document(
            session,
            url="https://fixture.invalid/source-match",
            category="html",
            text=f"{_FIXTURE_ONLY} source matched document content.",
            pages=[(1, "Preserved source matched page.")],
        )
        source_match.source_url = "https://fixture.invalid/excluded-source"
        canonical_match = _create_document(
            session,
            url="https://fixture.invalid/canonical-match",
            category="html",
            text=f"{_FIXTURE_ONLY} canonical matched document content.",
            pages=[(1, "Preserved canonical matched page.")],
        )
        canonical_match.canonical_url = "https://fixture.invalid/excluded-canonical"
        normal = _create_document(
            session,
            url="https://fixture.invalid/normal",
            category="html",
            text=f"{_FIXTURE_ONLY} normal document content remains indexed.",
        )
        excluded_ids = {source_match.id, canonical_match.id}
        normal_id = normal.id
    engine.dispose()

    summary = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=8,
        chunk_max_tokens=10,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
        exclude_urls=[
            "https://fixture.invalid/excluded-source",
            "https://fixture.invalid/excluded-canonical",
        ],
    )

    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        documents = session.scalars(select(CrawledDocument)).all()
        chunks = session.scalars(select(DocumentChunk)).all()
        pages = session.scalars(select(DocumentPage)).all()
    engine.dispose()

    assert summary.documents_excluded == 2
    assert summary.documents_indexed == 1
    assert summary.chunks_created > 0
    assert len(fake_embedder.encoded_texts) == summary.chunks_created
    assert {document.id for document in documents} == excluded_ids | {normal_id}
    assert {chunk.document_id for chunk in chunks} == {normal_id}
    assert {page.document_id for page in pages} == excluded_ids


def test_excluding_previously_indexed_document_deletes_only_its_chunks(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "exclude-later.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        excluded = _create_document(
            session,
            url="https://fixture.invalid/excluded-later",
            category="html",
            text=f"{_FIXTURE_ONLY} previously indexed content to exclude.",
            pages=[(1, "Original page record remains intact.")],
        )
        normal = _create_document(
            session,
            url="https://fixture.invalid/retained",
            category="html",
            text=f"{_FIXTURE_ONLY} another indexed document to retain.",
        )
        excluded_id = excluded.id
        normal_id = normal.id
    engine.dispose()

    initial = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=8,
        chunk_max_tokens=10,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
    )
    before_excluded_chunks = _load_chunks(db_path, excluded_id)
    before_normal_chunks = _load_chunks(db_path, normal_id)
    encoded_before_exclusion = len(fake_embedder.encoded_texts)

    excluded_run = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=8,
        chunk_max_tokens=10,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
        exclude_urls=["https://fixture.invalid/excluded-later"],
    )

    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        excluded_document = session.get(CrawledDocument, excluded_id)
        assert excluded_document is not None
        assert excluded_document.extracted_text.endswith("previously indexed content to exclude.")
        assert len(excluded_document.pages) == 1
        assert excluded_document.pages[0].text == "Original page record remains intact."
        remaining_chunks = session.scalars(select(DocumentChunk)).all()
    engine.dispose()

    assert initial.documents_indexed == 2
    assert before_excluded_chunks
    assert excluded_run.documents_excluded == 1
    assert excluded_run.chunks_deleted == len(before_excluded_chunks)
    assert _load_chunks(db_path, excluded_id) == []
    assert [chunk.id for chunk in _load_chunks(db_path, normal_id)] == [
        chunk.id for chunk in before_normal_chunks
    ]
    assert {chunk.document_id for chunk in remaining_chunks} == {normal_id}
    assert len(fake_embedder.encoded_texts) == encoded_before_exclusion


def test_indexer_cli_accepts_repeated_exclude_url_arguments() -> None:
    args = parse_indexer_args(
        [
            "--exclude-url",
            "https://fixture.invalid/one",
            "--exclude-url",
            "https://fixture.invalid/two",
        ]
    )

    assert args.exclude_url == [
        "https://fixture.invalid/one",
        "https://fixture.invalid/two",
    ]


def test_indexing_replaces_chunks_when_provenance_metadata_changes(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "metadata.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)

    text = f"{_FIXTURE_ONLY} unchanged source content for metadata reindexing."
    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/metadata",
            category="html",
            text=text,
        )
        document_id = document.id
    engine.dispose()

    initial = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=20,
        chunk_max_tokens=24,
        chunk_overlap_tokens=3,
        embedder=fake_embedder,
    )
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        document = session.get(CrawledDocument, document_id)
        assert document is not None
        document.title = "Updated fixture title"
        document.canonical_url = "https://fixture.invalid/updated-metadata"
    engine.dispose()

    updated = run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=20,
        chunk_max_tokens=24,
        chunk_overlap_tokens=3,
        embedder=fake_embedder,
    )
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()

    assert initial.documents_indexed == 1
    assert updated.documents_reindexed == 1
    assert updated.documents_skipped_unchanged == 0
    assert updated.chunks_deleted == initial.chunks_created
    assert all(chunk.title == "Updated fixture title" for chunk in chunks)
    assert all(chunk.embedding_json for chunk in chunks)
    assert all(
        chunk.canonical_url == "https://fixture.invalid/updated-metadata"
        for chunk in chunks
    )
    assert all(chunk.content_sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest() for chunk in chunks)
    engine.dispose()


def _load_chunks(db_path: Path, document_id: int) -> list[DocumentChunk]:
    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    engine.dispose()
    return chunks


def test_changed_model_reembeds_existing_chunks_and_keeps_chunk_ids(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "model-change.db"
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/model-change",
            category="html",
            text=f"{_FIXTURE_ONLY} model identity fixture passage.",
        )
        document_id = document.id
    engine.dispose()

    run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=30,
        chunk_max_tokens=32,
        chunk_overlap_tokens=2,
        embedder=fake_embedder,
    )
    before = _load_chunks(db_path, document_id)
    before_ids = [chunk.id for chunk in before]
    before_calls = len(fake_embedder.encoded_texts)

    replacement_embedder = FakePassageEmbedder("fixture/changed-model")
    run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=30,
        chunk_max_tokens=32,
        chunk_overlap_tokens=2,
        embedder=replacement_embedder,
    )
    after = _load_chunks(db_path, document_id)

    assert [chunk.id for chunk in after] == before_ids
    assert len(replacement_embedder.encoded_texts) == len(after)
    assert all(chunk.embedding_model == "fixture/changed-model" for chunk in after)
    assert len(fake_embedder.encoded_texts) == before_calls


def test_indexer_repairs_chunk_text_changed_without_hash_change(
    tmp_path: Path, fake_embedder: FakePassageEmbedder
) -> None:
    db_path = tmp_path / "altered-chunk-text.db"
    source_text = f"{_FIXTURE_ONLY} authoritative source passage for integrity repair."
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        document = _create_document(
            session,
            url="https://fixture.invalid/altered-chunk-text",
            category="html",
            text=source_text,
        )
        document_id = document.id
    engine.dispose()

    run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=64,
        chunk_max_tokens=64,
        chunk_overlap_tokens=4,
        embedder=fake_embedder,
    )
    original = _load_chunks(db_path, document_id)
    assert len(original) == 1
    original_hash = original[0].chunk_hash
    encoded_before = len(fake_embedder.encoded_texts)

    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        stored = session.get(DocumentChunk, original[0].id)
        assert stored is not None
        stored.text = "corrupted local chunk text with unchanged hash"
        assert stored.chunk_hash == original_hash
    engine.dispose()

    run_indexing_pipeline(
        db_path=db_path,
        chunk_target_tokens=64,
        chunk_max_tokens=64,
        chunk_overlap_tokens=4,
        embedder=fake_embedder,
    )
    repaired = _load_chunks(db_path, document_id)

    assert len(repaired) == 1
    assert repaired[0].text == source_text
    assert repaired[0].chunk_hash == original_hash
    assert len(fake_embedder.encoded_texts) == encoded_before + 1
    assert fake_embedder.encoded_texts[-1] == source_text
    assert repaired[0].embedding_json is not None
