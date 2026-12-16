"""Local FAISS IndexFlatIP vector store with persistence and staleness detection."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from AI.RAG.embedding_generator import (
    DEFAULT_EMBEDDING_MODEL_NAME,
    EMBEDDING_DIMENSION,
    encode_query,
    validate_embeddings,
)

INDEX_SCHEMA_VERSION = "1.0.0"
FAISS_INDEX_FILENAME = "faiss_index.bin"
CHUNK_MAPPING_FILENAME = "chunk_mapping.json"
INDEX_METADATA_FILENAME = "index_metadata.json"


class StaleIndexError(ValueError):
    """Raised when a persisted FAISS index does not match the current KB or model config."""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(65536), b""):
            h.update(block)
    return h.hexdigest()


class FAISSVectorStore:
    """Exact cosine-similarity FAISS IndexFlatIP store backed by normalized float32 vectors."""

    def __init__(
        self,
        index: faiss.IndexFlatIP,
        chunk_mapping: list[dict[str, Any]],
        metadata: dict[str, Any],
    ) -> None:
        self.index = index
        self.chunk_mapping = chunk_mapping
        self.metadata = metadata

    @classmethod
    def build(
        cls,
        chunks: list[dict[str, Any]],
        embeddings: np.ndarray,
        *,
        kb_version: str,
        kb_chunks_sha256: str,
        embedding_model_config: dict[str, Any],
    ) -> FAISSVectorStore:
        """Construct an in-memory IndexFlatIP store from ordered chunks and float32 vectors."""
        if not chunks:
            raise ValueError("Cannot build FAISS index from empty chunk list.")
        dim = int(embedding_model_config.get("dimension", EMBEDDING_DIMENSION))
        validate_embeddings(embeddings, expected_count=len(chunks), expected_dim=dim)

        index = faiss.IndexFlatIP(dim)
        index.add(np.ascontiguousarray(embeddings, dtype=np.float32))

        mapping: list[dict[str, Any]] = []
        for pos, ch in enumerate(chunks):
            entry: dict[str, Any] = {
                "vector_id": pos,
                "chunk_id": ch["chunk_id"],
                "doc_id": ch["doc_id"],
                "chunk_index": ch["chunk_index"],
                "token_count": ch["token_count"],
                "title": ch["title"],
                "text": ch["text"],
                "source_name": ch["source_name"],
                "source_ref": ch["source_ref"],
                "source_type": ch["source_type"],
                "domain": ch["domain"],
                "skills": list(ch.get("skills") or []),
                "esco_uris": list(ch.get("esco_uris") or []),
                "license": ch["license"],
                "verification_status": ch["verification_status"],
            }
            if isinstance(ch.get("metadata"), dict):
                entry["metadata"] = dict(ch["metadata"])
            mapping.append(entry)

        meta = {
            "index_schema_version": INDEX_SCHEMA_VERSION,
            "index_type": "IndexFlatIP",
            "similarity_metric": "cosine_similarity",
            "vector_count": len(mapping),
            "dimension": dim,
            "kb_version": kb_version,
            "kb_chunks_sha256": kb_chunks_sha256,
            "embedding_model_config": dict(embedding_model_config),
        }
        return cls(index=index, chunk_mapping=mapping, metadata=meta)

    def save(self, index_dir: Path | str) -> dict[str, Any]:
        """Persist FAISS index, chunk mapping, and checksummed metadata to index_dir."""
        out_dir = Path(index_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        idx_path = out_dir / FAISS_INDEX_FILENAME
        map_path = out_dir / CHUNK_MAPPING_FILENAME
        meta_path = out_dir / INDEX_METADATA_FILENAME

        faiss.write_index(self.index, str(idx_path))
        map_path.write_text(
            json.dumps(self.chunk_mapping, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        full_meta = dict(self.metadata)
        full_meta["artifact_checksums"] = {
            FAISS_INDEX_FILENAME: _sha256_file(idx_path),
            CHUNK_MAPPING_FILENAME: _sha256_file(map_path),
        }
        full_meta["artifact_sizes_bytes"] = {
            FAISS_INDEX_FILENAME: idx_path.stat().st_size,
            CHUNK_MAPPING_FILENAME: map_path.stat().st_size,
        }
        meta_path.write_text(
            json.dumps(full_meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self.metadata = full_meta
        return full_meta

    @classmethod
    def load(
        cls,
        index_dir: Path | str,
        *,
        expected_kb_chunks_sha256: str | None = None,
        expected_model_name: str | None = None,
        expected_dimension: int = EMBEDDING_DIMENSION,
    ) -> FAISSVectorStore:
        """Load persisted FAISS index with integrity and staleness verification."""
        in_dir = Path(index_dir)
        idx_path = in_dir / FAISS_INDEX_FILENAME
        map_path = in_dir / CHUNK_MAPPING_FILENAME
        meta_path = in_dir / INDEX_METADATA_FILENAME

        for p in (idx_path, map_path, meta_path):
            if not p.is_file():
                raise FileNotFoundError(f"Missing vector index artifact: {p}")

        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Corrupted index metadata JSON at {meta_path}: {exc}") from exc

        # Staleness checks
        if expected_kb_chunks_sha256 and meta.get("kb_chunks_sha256") != expected_kb_chunks_sha256:
            raise StaleIndexError(
                "Persisted FAISS index is stale: kb_chunks_sha256 does not match current knowledge base."
            )
        model_cfg = meta.get("embedding_model_config") or {}
        if expected_model_name and model_cfg.get("model_name") != expected_model_name:
            raise StaleIndexError(
                f"Persisted FAISS index model mismatch: expected {expected_model_name!r}, "
                f"found {model_cfg.get('model_name')!r}."
            )
        if int(meta.get("dimension") or 0) != expected_dimension:
            raise StaleIndexError(
                f"Persisted FAISS index dimension mismatch: expected {expected_dimension}, "
                f"found {meta.get('dimension')!r}."
            )

        # Artifact integrity checksums
        checksums = meta.get("artifact_checksums") or {}
        for fname, path in ((FAISS_INDEX_FILENAME, idx_path), (CHUNK_MAPPING_FILENAME, map_path)):
            expected_hash = checksums.get(fname)
            if not expected_hash or _sha256_file(path) != expected_hash:
                raise ValueError(f"Checksum verification failed for index artifact: {path}")

        try:
            index = faiss.read_index(str(idx_path))
            mapping = json.loads(map_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Failed to load FAISS index or mapping: {exc}") from exc

        if not isinstance(mapping, list) or index.ntotal != len(mapping):
            raise ValueError(
                f"Corrupted index: FAISS vector count ({index.ntotal}) != mapping length ({len(mapping) if isinstance(mapping, list) else 'invalid'})."
            )
        return cls(index=index, chunk_mapping=mapping, metadata=meta)

    def search(self, query_vector: np.ndarray, *, top_k: int = 5) -> list[dict[str, Any]]:
        """Run exact cosine-similarity search for a (1, D) float32 query vector."""
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        dim = int(self.metadata.get("dimension", EMBEDDING_DIMENSION))
        validate_embeddings(query_vector, expected_count=1, expected_dim=dim)

        k = min(top_k, self.index.ntotal)
        if k == 0:
            return []
        scores, indices = self.index.search(np.ascontiguousarray(query_vector, dtype=np.float32), k)

        results: list[dict[str, Any]] = []
        for rank, (score, idx) in enumerate(zip(scores[0], indices[0]), start=1):
            if idx < 0 or idx >= len(self.chunk_mapping):
                continue
            record = dict(self.chunk_mapping[int(idx)])
            record["rank"] = rank
            record["score"] = round(float(score), 6)
            results.append(record)
        return results

    def search_text(
        self,
        query: str,
        *,
        top_k: int = 5,
        model: Any = None,
    ) -> list[dict[str, Any]]:
        """Encode a natural-language query and return top-K matching chunks."""
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if not isinstance(query, str) or not query.strip():
            return []
        model_name = (self.metadata.get("embedding_model_config") or {}).get(
            "model_name", DEFAULT_EMBEDDING_MODEL_NAME
        )
        q_vec = encode_query(query, model_name=model_name, normalize=True, model=model)
        return self.search(q_vec, top_k=top_k)
