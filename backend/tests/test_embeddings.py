"""Offline tests for local multilingual embedding behavior."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.retrieval.embeddings import (
    EmbeddingModelError,
    LocalMultilingualEmbedder,
)
from app.retrieval.database import resolve_repository_path
from app.core.config import get_settings


class FakeBackend:
    def __init__(self, *, dimension: int = 384, non_finite: bool = False) -> None:
        self.dimension = dimension
        self.non_finite = non_finite
        self.calls: list[list[str]] = []

    def encode_token_states(self, texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        self.calls.append(texts)
        hidden = np.zeros((len(texts), 3, self.dimension), dtype=np.float32)
        hidden[:, 0, 0] = 3.0
        hidden[:, 0, 1] = 4.0
        hidden[:, 1, 0] = 0.0
        hidden[:, 1, 1] = 2.0
        if self.non_finite:
            hidden[0, 0, 0] = np.nan
        mask = np.tile(np.array([[1, 1, 0]], dtype=np.int64), (len(texts), 1))
        return hidden, mask


def test_e5_query_and_passage_prefixes_cover_english_hindi_and_hinglish() -> None:
    backend = FakeBackend()
    embedder = LocalMultilingualEmbedder("unused", backend=backend)

    embedder.embed_query("What is a savings account?")
    embedder.embed_query("बचत खाता क्या है?")
    embedder.embed_query("Savings account kaise kholun?")
    embedder.embed_passages(
        [
            "A savings account is a deposit account.",
            "बचत खाता एक जमा खाता है।",
            "Savings account mein paise jama hote hain.",
        ]
    )

    assert backend.calls == [
        ["query: What is a savings account?"],
        ["query: बचत खाता क्या है?"],
        ["query: Savings account kaise kholun?"],
        [
            "passage: A savings account is a deposit account.",
            "passage: बचत खाता एक जमा खाता है।",
            "passage: Savings account mein paise jama hote hain.",
        ],
    ]


def test_embeddings_apply_attention_mask_mean_pooling_and_l2_normalization() -> None:
    backend = FakeBackend()
    vector = LocalMultilingualEmbedder("unused", backend=backend).embed_query("English")

    assert vector is not None
    assert len(vector) == 384
    assert all(np.isfinite(vector))
    assert vector[0] == pytest.approx(3 / np.sqrt(45))
    assert vector[1] == pytest.approx(6 / np.sqrt(45))
    assert np.linalg.norm(vector) == pytest.approx(1.0)


def test_empty_inputs_do_not_load_backend() -> None:
    embedder = LocalMultilingualEmbedder(Path("missing"))

    assert embedder.embed_query(" \n ") is None
    assert embedder.embed_passages([]) == []
    assert embedder._backend is None


def test_missing_local_model_has_actionable_error(tmp_path: Path) -> None:
    embedder = LocalMultilingualEmbedder(tmp_path / "absent-model")

    with pytest.raises(EmbeddingModelError, match="Download intfloat/multilingual-e5-small"):
        embedder.embed_query("fixture query")


def test_invalid_model_directory_is_rejected_safely(tmp_path: Path) -> None:
    invalid_path = tmp_path / "not-a-directory"
    invalid_path.write_text("not model data", encoding="utf-8")
    embedder = LocalMultilingualEmbedder(invalid_path)

    with pytest.raises(
        EmbeddingModelError,
        match="Local embedding model directory not found",
    ):
        embedder.embed_query("fixture query")


def test_valid_local_model_directory_loads_and_returns_finite_384_vector(
    tmp_path: Path,
) -> None:
    model_path = tmp_path / "local-model"
    model_path.mkdir()
    backend = FakeBackend()
    loaded_paths: list[Path] = []

    def load_local_backend(path: Path) -> FakeBackend:
        loaded_paths.append(path)
        return backend

    embedder = LocalMultilingualEmbedder(
        model_path,
        backend_factory=load_local_backend,
    )

    vector = embedder.embed_query("fixture query")

    assert loaded_paths == [model_path]
    assert vector is not None
    assert len(vector) == 384
    assert all(np.isfinite(component) for component in vector)


def test_installed_local_e5_model_loads_and_embeds_query() -> None:
    model_path = resolve_repository_path(get_settings().embedding_model_path)
    if not model_path.is_dir():
        pytest.skip("local E5 model is not installed")

    vector = LocalMultilingualEmbedder(model_path).embed_query("fixture query")

    assert vector is not None
    assert len(vector) == 384
    assert all(np.isfinite(component) for component in vector)


def test_model_loading_failure_is_reported_without_fallback(tmp_path: Path) -> None:
    def failing_loader(_model_path: Path) -> FakeBackend:
        raise OSError("fixture load failure")

    embedder = LocalMultilingualEmbedder(
        tmp_path,
        backend_factory=failing_loader,
    )

    with pytest.raises(EmbeddingModelError, match="fixture load failure"):
        embedder.embed_query("fixture query")


@pytest.mark.parametrize(
    ("backend", "message"),
    [
        (FakeBackend(dimension=383), "Expected model output shape"),
        (FakeBackend(non_finite=True), "non-finite token values"),
    ],
)
def test_invalid_model_output_is_rejected(backend: FakeBackend, message: str) -> None:
    embedder = LocalMultilingualEmbedder("unused", backend=backend)

    with pytest.raises(EmbeddingModelError, match=message):
        embedder.embed_query("fixture query")
