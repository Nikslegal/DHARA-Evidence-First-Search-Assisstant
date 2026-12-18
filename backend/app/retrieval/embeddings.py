"""Local, CPU-friendly multilingual E5 embedding generation."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Protocol, Sequence

import numpy as np


MODEL_ID = "intfloat/multilingual-e5-small"
EXPECTED_DIMENSION = 384
MAX_SEQUENCE_LENGTH = 512


class EmbeddingModelError(RuntimeError):
    """Raised when the local embedding model is missing or cannot be used."""


class EmbeddingBackend(Protocol):
    """Backend returning final token states and their attention masks."""

    def encode_token_states(
        self, texts: Sequence[str]
    ) -> tuple[np.ndarray, np.ndarray]: ...


class PassageEmbedder(Protocol):
    """Interface consumed by the indexing pipeline."""

    model_id: str
    dimension: int

    def embed_passages(self, passages: Sequence[str]) -> list[list[float]]: ...


class _TransformersCpuBackend:
    """Minimal Transformers adapter; it never resolves model files from the network."""

    def __init__(self, model_path: Path) -> None:
        if not model_path.is_dir():
            raise EmbeddingModelError(
                f"Local embedding model directory not found at {model_path}. "
                "Download intfloat/multilingual-e5-small into this directory; "
                "see the model setup instructions in backend/README.md."
            )
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer
        except ImportError as exc:
            raise EmbeddingModelError(
                "Embedding dependencies are missing. Install backend/requirements.txt."
            ) from exc

        try:
            self._torch = torch
            self._tokenizer = AutoTokenizer.from_pretrained(
                str(model_path), local_files_only=True
            )
            self._model = AutoModel.from_pretrained(
                str(model_path), local_files_only=True
            )
            self._model.to("cpu")
            self._model.eval()
        except Exception as exc:
            raise EmbeddingModelError(
                f"Could not load local embedding model from {model_path}: {exc}"
            ) from exc

    def encode_token_states(
        self, texts: Sequence[str]
    ) -> tuple[np.ndarray, np.ndarray]:
        try:
            tokens = self._tokenizer(
                list(texts),
                padding=True,
                truncation=True,
                max_length=MAX_SEQUENCE_LENGTH,
                return_tensors="pt",
            )
            with self._torch.inference_mode():
                output = self._model(**tokens)
            hidden_states = output.last_hidden_state.detach().cpu().numpy()
            attention_mask = tokens["attention_mask"].detach().cpu().numpy()
            return hidden_states, attention_mask
        except Exception as exc:
            raise EmbeddingModelError(f"Local embedding inference failed: {exc}") from exc


class LocalMultilingualEmbedder:
    """Lazily load E5 locally and return finite, L2-normalized embeddings."""

    def __init__(
        self,
        model_path: Path | str,
        *,
        model_id: str = MODEL_ID,
        dimension: int = EXPECTED_DIMENSION,
        batch_size: int = 8,
        backend: EmbeddingBackend | None = None,
        backend_factory: Callable[[Path], EmbeddingBackend] | None = None,
    ) -> None:
        if dimension != EXPECTED_DIMENSION:
            raise ValueError(f"{MODEL_ID} requires dimension {EXPECTED_DIMENSION}")
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self.model_path = Path(model_path)
        self.model_id = model_id
        self.dimension = dimension
        self.batch_size = batch_size
        self._backend = backend
        self._backend_factory = backend_factory

    def embed_query(self, query: str) -> list[float] | None:
        """Embed a query using E5's query prefix; blank input does not load the model."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if not query.strip():
            return None
        return self._embed([f"query: {query}"])[0]

    def embed_passages(self, passages: Sequence[str]) -> list[list[float]]:
        """Embed document passages using E5's passage prefix."""
        texts = list(passages)
        if not texts:
            return []
        if any(not isinstance(text, str) for text in texts):
            raise TypeError("passages must contain only strings")
        if any(not text.strip() for text in texts):
            raise ValueError("passages must not contain empty text")
        prefixed = [f"passage: {text}" for text in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(prefixed), self.batch_size):
            vectors.extend(self._embed(prefixed[start : start + self.batch_size]))
        return vectors

    def _get_backend(self) -> EmbeddingBackend:
        if self._backend is None:
            try:
                factory = self._backend_factory or _TransformersCpuBackend
                self._backend = factory(self.model_path)
            except EmbeddingModelError:
                raise
            except Exception as exc:
                raise EmbeddingModelError(
                    f"Could not initialize local embedding model at {self.model_path}: {exc}"
                ) from exc
        return self._backend

    def _embed(self, prefixed_texts: Sequence[str]) -> list[list[float]]:
        backend = self._get_backend()
        try:
            hidden_states, attention_mask = backend.encode_token_states(prefixed_texts)
        except EmbeddingModelError:
            raise
        except Exception as exc:
            raise EmbeddingModelError(f"Local embedding inference failed: {exc}") from exc
        hidden = np.asarray(hidden_states, dtype=np.float32)
        mask = np.asarray(attention_mask)
        if hidden.ndim != 3 or mask.shape != hidden.shape[:2]:
            raise EmbeddingModelError("Model returned incompatible token states and attention mask")
        if hidden.shape[0] != len(prefixed_texts) or hidden.shape[2] != self.dimension:
            raise EmbeddingModelError(
                f"Expected model output shape (batch, tokens, {self.dimension}); "
                f"received {hidden.shape}"
            )
        if not np.isfinite(hidden).all():
            raise EmbeddingModelError("Model returned non-finite token values")

        weights = (mask != 0).astype(np.float32)[..., None]
        token_counts = weights.sum(axis=1)
        if np.any(token_counts == 0):
            raise EmbeddingModelError("Model returned an empty attention mask")
        pooled = (hidden * weights).sum(axis=1) / token_counts
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or np.any(norms == 0):
            raise EmbeddingModelError("Cannot normalize an empty or non-finite embedding")
        normalized = pooled / norms
        if not np.isfinite(normalized).all():
            raise EmbeddingModelError("Normalized embedding contains non-finite values")
        return normalized.astype(np.float32).tolist()
