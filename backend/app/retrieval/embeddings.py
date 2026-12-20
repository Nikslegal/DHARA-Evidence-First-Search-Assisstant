"""Local, CPU-friendly multilingual E5 embedding generation."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Protocol, Sequence

import numpy as np
import httpx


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


class _OnnxCpuBackend:
    """ONNX Runtime CPU adapter returning token states and attention masks."""

    def __init__(self, model_path: Path) -> None:
        if not model_path.is_file():
            raise EmbeddingModelError(
                f"ONNX embedding model not found at {model_path}. "
                "Check EMBEDDING_ONNX_MODEL_PATH."
            )
        tokenizer_path = model_path.parent
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer
        except ImportError as exc:
            raise EmbeddingModelError(
                "ONNX dependencies are missing. Install onnxruntime and transformers."
            ) from exc

        try:
            self._tokenizer = AutoTokenizer.from_pretrained(
                str(tokenizer_path), local_files_only=True
            )
            self._session = ort.InferenceSession(
                str(model_path), providers=["CPUExecutionProvider"]
            )
            self._input_names = {item.name for item in self._session.get_inputs()}
            required = {"input_ids", "attention_mask"}
            if not required.issubset(self._input_names):
                raise ValueError("ONNX model is missing required tokenizer inputs")
        except Exception as exc:
            raise EmbeddingModelError(
                f"Could not load ONNX embedding model from {model_path}: {exc}"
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
                return_tensors="np",
            )
            input_ids = np.asarray(tokens["input_ids"], dtype=np.int64)
            attention_mask = np.asarray(tokens["attention_mask"], dtype=np.int64)
            feed = {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
            }
            if "token_type_ids" in self._input_names:
                feed["token_type_ids"] = np.asarray(
                    tokens.get("token_type_ids", np.zeros_like(input_ids)),
                    dtype=np.int64,
                )
            output = self._session.run(None, feed)
            if not output:
                raise ValueError("ONNX model returned no outputs")
            return np.asarray(output[0]), attention_mask
        except Exception as exc:
            raise EmbeddingModelError(f"ONNX embedding inference failed: {exc}") from exc


class _HuggingFaceApiBackend:
    """Hugging Face Inference API adapter for feature extraction."""

    def __init__(self, model_id: str, api_token: str | None, timeout_seconds: float) -> None:
        if not api_token or not api_token.strip():
            raise EmbeddingModelError("HF_API_TOKEN is required when hf_api backend is selected.")
        self._url = f"https://router.huggingface.co/hf-inference/models/{model_id}/pipeline/feature-extraction"
        self._headers = {"Authorization": f"Bearer {api_token.strip()}"}
        self._timeout = timeout_seconds

    def encode_token_states(self, texts: Sequence[str]) -> tuple[np.ndarray, np.ndarray]:
        try:
            response = httpx.post(
                self._url,
                headers=self._headers,
                json={"inputs": list(texts), "options": {"wait_for_model": True}},
                timeout=self._timeout,
            )
            response.raise_for_status()
            vectors = np.asarray(response.json(), dtype=np.float32)
        except Exception as exc:
            raise EmbeddingModelError(f"Hugging Face API embedding request failed: {exc}") from exc
        if vectors.ndim == 2 and vectors.shape == (len(texts), EXPECTED_DIMENSION):
            vectors = vectors[:, None, :]
            return vectors, np.ones((len(texts), 1), dtype=np.int64)
        if vectors.ndim == 3 and vectors.shape[0] == len(texts) and vectors.shape[2] == EXPECTED_DIMENSION:
            return vectors, np.ones(vectors.shape[:2], dtype=np.int64)
        raise EmbeddingModelError(f"Hugging Face API returned unexpected shape {vectors.shape}")


def create_local_embedder(
    model_path: Path | str,
    *,
    model_id: str = MODEL_ID,
    dimension: int = EXPECTED_DIMENSION,
    backend: str = "pytorch",
    onnx_model_path: Path | str | None = None,
    hf_api_token: str | None = None,
    hf_api_timeout_seconds: float = 30.0,
    batch_size: int = 8,
) -> "LocalMultilingualEmbedder":
    """Create the explicitly selected local embedding backend."""
    if backend == "pytorch":
        return LocalMultilingualEmbedder(
            model_path,
            model_id=model_id,
            dimension=dimension,
            batch_size=batch_size,
        )
    if backend == "onnx":
        if onnx_model_path is None:
            raise EmbeddingModelError(
                "ONNX backend selected but EMBEDDING_ONNX_MODEL_PATH is not configured."
            )
        return LocalMultilingualEmbedder(
            onnx_model_path,
            model_id=model_id,
            dimension=dimension,
            batch_size=batch_size,
            backend_factory=_OnnxCpuBackend,
        )
    if backend == "hf_api":
        api_backend = _HuggingFaceApiBackend(model_id, hf_api_token, hf_api_timeout_seconds)
        return LocalMultilingualEmbedder(
            "", model_id=model_id, dimension=dimension, batch_size=batch_size, backend=api_backend
        )
    raise EmbeddingModelError(
        f"Unsupported EMBEDDING_BACKEND '{backend}'. Choose 'pytorch', 'onnx', or 'hf_api'."
    )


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
