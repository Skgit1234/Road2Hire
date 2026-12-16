"""End-to-end knowledge base loading, FAISS index building, and semantic search."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from AI.RAG.embedding_generator import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_EMBEDDING_MODEL_NAME,
    EMBEDDING_DIMENSION,
    generate_chunk_embeddings,
)
from AI.RAG.knowledge_base_builder import DEFAULT_KB_OUTPUT_DIR
from AI.RAG.vector_store import FAISSVectorStore

DEFAULT_INDEX_DIR = DEFAULT_KB_OUTPUT_DIR / "index"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def load_kb_chunks(
    kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
) -> tuple[list[dict[str, Any]], str, str]:
    """Load and checksum-verify chunks.jsonl from kb_dir."""
    base = Path(kb_dir)
    meta_path = base / "metadata.json"
    chunks_path = base / "chunks.jsonl"

    if not meta_path.is_file():
        raise FileNotFoundError(f"Knowledge base metadata not found: {meta_path}")
    if not chunks_path.is_file():
        raise FileNotFoundError(f"Knowledge base chunks file not found: {chunks_path}")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    kb_version = str(meta.get("kb_version") or "unknown")
    expected_sha = ((meta.get("files") or {}).get("chunks.jsonl") or {}).get("sha256")
    actual_sha = _sha256_file(chunks_path)
    if expected_sha and actual_sha != expected_sha:
        raise ValueError(
            f"Knowledge base chunks.jsonl checksum mismatch: expected {expected_sha}, got {actual_sha}"
        )

    chunks: list[dict[str, Any]] = []
    with chunks_path.open("r", encoding="utf-8") as fp:
        for line in fp:
            stripped = line.strip()
            if stripped:
                chunks.append(json.loads(stripped))

    if not chunks:
        raise ValueError(f"Knowledge base chunks.jsonl is empty: {chunks_path}")
    return chunks, kb_version, actual_sha


def build_vector_index(
    *,
    kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
    index_dir: Path | str = DEFAULT_INDEX_DIR,
    model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
    batch_size: int = DEFAULT_BATCH_SIZE,
    model: Any = None,
) -> dict[str, Any]:
    """Generate MiniLM embeddings for KB chunks and persist a FAISS IndexFlatIP store."""
    chunks, kb_version, chunks_sha = load_kb_chunks(kb_dir)

    emb_out = generate_chunk_embeddings(
        chunks,
        model_name=model_name,
        batch_size=batch_size,
        normalize=True,
        model=model,
    )

    t_idx = time.perf_counter()
    store = FAISSVectorStore.build(
        chunks,
        emb_out["embeddings"],
        kb_version=kb_version,
        kb_chunks_sha256=chunks_sha,
        embedding_model_config=emb_out["model_config"],
    )
    saved_meta = store.save(index_dir)
    index_build_sec = round(time.perf_counter() - t_idx, 4)

    return {
        "index_dir": str(Path(index_dir)),
        "kb_version": kb_version,
        "kb_chunks_sha256": chunks_sha,
        "vector_count": saved_meta["vector_count"],
        "dimension": saved_meta["dimension"],
        "embedding_time_sec": emb_out["elapsed_seconds"],
        "index_build_time_sec": index_build_sec,
        "artifact_sizes_bytes": saved_meta["artifact_sizes_bytes"],
        "artifact_checksums": saved_meta["artifact_checksums"],
    }


def load_vector_index(
    *,
    index_dir: Path | str = DEFAULT_INDEX_DIR,
    kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
    check_staleness: bool = True,
    expected_model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
    expected_dimension: int = EMBEDDING_DIMENSION,
) -> FAISSVectorStore:
    """Load persisted FAISS index, verifying staleness against kb_dir when enabled."""
    expected_sha: str | None = None
    if check_staleness:
        meta_path = Path(kb_dir) / "metadata.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expected_sha = ((meta.get("files") or {}).get("chunks.jsonl") or {}).get("sha256")
    return FAISSVectorStore.load(
        index_dir,
        expected_kb_chunks_sha256=expected_sha,
        expected_model_name=expected_model_name,
        expected_dimension=expected_dimension,
    )


def search_knowledge_base(
    query: str,
    *,
    top_k: int = 5,
    index_dir: Path | str = DEFAULT_INDEX_DIR,
    kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
    store: FAISSVectorStore | None = None,
    model: Any = None,
) -> dict[str, Any]:
    """Perform safe semantic search, handling empty queries and missing indexes gracefully."""
    if not isinstance(query, str) or not query.strip():
        return {
            "status": "empty_query",
            "query": query,
            "results": [],
            "warning": "Query text is empty or whitespace-only.",
        }
    if not isinstance(top_k, int) or top_k <= 0:
        return {
            "status": "invalid_top_k",
            "query": query,
            "results": [],
            "warning": "top_k must be a positive integer.",
        }

    t0 = time.perf_counter()
    try:
        active_store = store if store is not None else load_vector_index(
            index_dir=index_dir,
            kb_dir=kb_dir,
        )
    except FileNotFoundError as exc:
        return {
            "status": "index_missing",
            "query": query,
            "results": [],
            "warning": str(exc),
        }
    except Exception as exc:
        return {
            "status": "index_error",
            "query": query,
            "results": [],
            "warning": str(exc),
        }

    results = active_store.search_text(query, top_k=top_k, model=model)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "status": "success",
        "query": query,
        "top_k": top_k,
        "result_count": len(results),
        "latency_ms": elapsed_ms,
        "results": results,
    }


if __name__ == "__main__":
    summary = build_vector_index()
    print(json.dumps(summary, indent=2))
