"""Reusable MiniLM embedding generation for Phase 12 RAG vector indexing."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from AI.Skill_Extraction.skill_embeddings import (
    DEFAULT_MODEL_NAME as DEFAULT_EMBEDDING_MODEL_NAME,
    _load_model,
)

EMBEDDING_DIMENSION = 384
DEFAULT_BATCH_SIZE = 64


def format_chunk_for_embedding(chunk: dict[str, Any]) -> str:
    """Format a knowledge chunk deterministically for dense embedding."""
    title = str(chunk.get("title") or "").strip()
    text = str(chunk.get("text") or "").strip()
    if title and text:
        return f"{title}: {text}"
    return text or title


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """L2-normalize a 2D float32 array row-wise for cosine similarity via inner product."""
    arr = np.ascontiguousarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("Cannot normalize zero-norm embedding vector.")
    return np.ascontiguousarray(arr / norms, dtype=np.float32)


def validate_embeddings(
    vectors: np.ndarray,
    *,
    expected_count: int | None = None,
    expected_dim: int = EMBEDDING_DIMENSION,
) -> None:
    """Validate embedding array shape, float32 dtype, finiteness, and non-zero norms."""
    if not isinstance(vectors, np.ndarray):
        raise TypeError(f"Expected numpy.ndarray, got {type(vectors).__name__}")
    if vectors.ndim != 2:
        raise ValueError(f"Expected 2D embedding matrix, got shape {vectors.shape}")
    if vectors.dtype != np.float32:
        raise ValueError(f"Expected float32 embeddings, got {vectors.dtype}")
    if expected_count is not None and vectors.shape[0] != expected_count:
        raise ValueError(
            f"Vector count mismatch: expected {expected_count}, got {vectors.shape[0]}"
        )
    if vectors.shape[1] != expected_dim:
        raise ValueError(
            f"Embedding dimension mismatch: expected {expected_dim}, got {vectors.shape[1]}"
        )
    if not np.isfinite(vectors).all():
        raise ValueError("Embeddings contain NaN or infinite values.")
    norms = np.linalg.norm(vectors, axis=1)
    if np.any(norms <= 0):
        raise ValueError("Embeddings contain zero-norm vectors.")


def generate_chunk_embeddings(
    chunks: list[dict[str, Any]],
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
    batch_size: int = DEFAULT_BATCH_SIZE,
    normalize: bool = True,
    model: Any = None,
) -> dict[str, Any]:
    """Generate deterministic float32 embeddings for ordered knowledge chunks."""
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("chunks must be a non-empty list of chunk dictionaries.")
    if batch_size <= 0:
        raise ValueError("batch_size must be a positive integer.")

    texts: list[str] = []
    chunk_ids: list[str] = []
    for chunk in chunks:
        cid = str(chunk.get("chunk_id") or "").strip()
        formatted = format_chunk_for_embedding(chunk)
        if not cid or not formatted:
            raise ValueError("Every chunk must have a non-empty chunk_id and text/title.")
        chunk_ids.append(cid)
        texts.append(formatted)

    encoder = model if model is not None else _load_model(model_name)
    t0 = time.perf_counter()
    raw_vecs = encoder.encode(
        texts,
        batch_size=batch_size,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=normalize,
    )
    vectors = np.ascontiguousarray(raw_vecs, dtype=np.float32)
    if normalize:
        vectors = l2_normalize(vectors)
    validate_embeddings(vectors, expected_count=len(chunks), expected_dim=EMBEDDING_DIMENSION)
    elapsed = round(time.perf_counter() - t0, 4)

    return {
        "embeddings": vectors,
        "chunk_ids": chunk_ids,
        "elapsed_seconds": elapsed,
        "model_config": {
            "model_name": model_name,
            "dimension": EMBEDDING_DIMENSION,
            "normalized": normalize,
            "dtype": "float32",
            "batch_size": batch_size,
        },
    }


def encode_query(
    query: str,
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
    normalize: bool = True,
    model: Any = None,
) -> np.ndarray:
    """Encode a single non-empty query string into a (1, 384) float32 vector."""
    if not isinstance(query, str):
        raise TypeError(f"Expected string query, got {type(query).__name__}")
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Query string must not be empty.")

    encoder = model if model is not None else _load_model(model_name)
    raw = encoder.encode(
        [cleaned],
        batch_size=1,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=normalize,
    )
    vec = np.ascontiguousarray(raw, dtype=np.float32)
    if normalize:
        vec = l2_normalize(vec)
    validate_embeddings(vec, expected_count=1, expected_dim=EMBEDDING_DIMENSION)
    return vec
