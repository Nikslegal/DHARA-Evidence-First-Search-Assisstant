"""Offline tests for local multilingual embedding behavior."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.retrieval.embeddings import (
    EmbeddingModelError,
    LocalMultilingualEmbedder,
    _HuggingFaceApiBackend,
    create_local_embedder,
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
    pytest.importorskip("torch")
    model_path = resolve_repository_path(get_settings().embedding_model_path)
    if not model_path.is_dir():
        pytest.skip("local E5 model is not installed")

    vector = LocalMultilingualEmbedder(model_path).embed_query("fixture query")

    assert vector is not None
    assert len(vector) == 384
    assert all(np.isfinite(component) for component in vector)


@pytest.mark.parametrize("response_shape", [(2, 384), (2, 3, 384)])
def test_hf_api_backend_embeds_prefixed_inputs(monkeypatch, response_shape) -> None:
    import httpx

    sent = {}

    class Response:
        def __init__(self, batch):
            self.batch = batch

        def raise_for_status(self):
            pass

        def json(self):
            shape = ((self.batch, 384) if len(response_shape) == 2
                     else (self.batch, response_shape[1], 384))
            return np.ones(shape, dtype=np.float32).tolist()

    def fake_post(url, **kwargs):
        sent.update(url=url, **kwargs)
        return Response(len(kwargs["json"]["inputs"]))

    monkeypatch.setattr(httpx, "post", fake_post)
    embedder = create_local_embedder("unused", backend="hf_api", hf_api_token=" token ")
    query = embedder.embed_query("q")
    passages = embedder.embed_passages(["p"])
    assert query is not None and np.linalg.norm(query) == pytest.approx(1)
    assert np.linalg.norm(passages[0]) == pytest.approx(1)
    assert sent["json"]["inputs"] == ["passage: p"]
    assert sent["url"] == (
        "https://router.huggingface.co/hf-inference/models/"
        "intfloat/multilingual-e5-small/pipeline/feature-extraction"
    )
    assert sent["headers"]["Authorization"] == "Bearer token"


def test_hf_api_requires_token_and_reports_http_error(monkeypatch) -> None:
    import httpx

    with pytest.raises(EmbeddingModelError, match="HF_API_TOKEN"):
        create_local_embedder("unused", backend="hf_api")

    def fail(*args, **kwargs):
        request = httpx.Request("POST", "https://huggingface.co/")
        response = httpx.Response(503, request=request)
        raise httpx.HTTPStatusError("unavailable", request=request, response=response)

    monkeypatch.setattr(httpx, "post", fail)
    with pytest.raises(EmbeddingModelError, match="API embedding request failed"):
        create_local_embedder("unused", backend="hf_api", hf_api_token="x").embed_query("q")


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
