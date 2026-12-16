"""Automated tests for Phase 12 Embedding Generation and FAISS Vector Store."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from AI.RAG import (
    DEFAULT_EMBEDDING_MODEL_NAME,
    EMBEDDING_DIMENSION,
    FAISSVectorStore,
    StaleIndexError,
    build_vector_index,
    encode_query,
    generate_chunk_embeddings,
    load_vector_index,
    search_knowledge_base,
    validate_embeddings,
)


class _DeterministicStubEncoder:
    """Fast deterministic 384-d encoder for unit tests (no model download or slow CPU load)."""

    def encode(
        self,
        texts: list[str],
        batch_size: int = 64,
        show_progress_bar: bool = False,
        convert_to_numpy: bool = True,
        normalize_embeddings: bool = True,
    ) -> np.ndarray:
        vecs = np.zeros((len(texts), EMBEDDING_DIMENSION), dtype=np.float32)
        for i, txt in enumerate(texts):
            cf = txt.casefold()
            # Project domain keywords onto distinct orthogonal subspaces for realistic semantic ranking
            if "docker" in cf or "kubernetes" in cf:
                vecs[i, 0] += 3.0
            if "python" in cf or "fastapi" in cf:
                vecs[i, 1] += 3.0
            if "cybersecurity" in cf or "owasp" in cf:
                vecs[i, 2] += 3.0
            if "pytest" in cf or "testing" in cf:
                vecs[i, 3] += 3.0
            # Small deterministic hash residual so no vector is ever zero-norm
            digest = hashlib.sha256(cf.encode("utf-8")).digest()
            for b_idx in range(16):
                vecs[i, 16 + b_idx] = (digest[b_idx] / 255.0) + 0.05
        if normalize_embeddings:
            norms = np.linalg.norm(vecs, axis=1, keepdims=True)
            vecs = (vecs / norms).astype(np.float32)
        return vecs


def _sample_chunks() -> list[dict]:
    return [
        {
            "chunk_id": "doc_1::chunk_0000",
            "doc_id": "doc_1",
            "chunk_index": 0,
            "token_count": 20,
            "title": "Docker and Kubernetes Guide",
            "text": "Learn Docker containers and Kubernetes deployments.",
            "source_name": "CNCF",
            "source_ref": "https://kubernetes.io/docs/home/",
            "source_type": "official_documentation",
            "domain": "cloud_devops",
            "skills": ["Docker", "Kubernetes"],
            "esco_uris": [],
            "license": "CC-BY-4.0",
            "verification_status": "verified",
            "metadata": {"url_verified": True, "content_origin": "external_official"},
        },
        {
            "chunk_id": "doc_2::chunk_0000",
            "doc_id": "doc_2",
            "chunk_index": 0,
            "token_count": 18,
            "title": "Python FastAPI Tutorial",
            "text": "Build REST APIs in Python with FastAPI.",
            "source_name": "FastAPI",
            "source_ref": "https://fastapi.tiangolo.com/",
            "source_type": "official_documentation",
            "domain": "software_development",
            "skills": ["Python", "FastAPI"],
            "esco_uris": [],
            "license": "MIT",
            "verification_status": "verified",
            "metadata": {"url_verified": True, "content_origin": "external_official"},
        },
        {
            "chunk_id": "doc_3::chunk_0000",
            "doc_id": "doc_3",
            "chunk_index": 0,
            "token_count": 16,
            "title": "OWASP Top 10",
            "text": "Cybersecurity fundamentals for web applications.",
            "source_name": "OWASP",
            "source_ref": "https://owasp.org/www-project-top-ten/",
            "source_type": "official_documentation",
            "domain": "cybersecurity",
            "skills": ["Cybersecurity"],
            "esco_uris": [],
            "license": "CC-BY-SA-4.0",
            "verification_status": "verified",
        },
        {
            "chunk_id": "doc_4::chunk_0000",
            "doc_id": "doc_4",
            "chunk_index": 0,
            "token_count": 15,
            "title": "Pytest Guide",
            "text": "Automated software testing with pytest fixtures.",
            "source_name": "Pytest",
            "source_ref": "https://docs.pytest.org/en/stable/",
            "source_type": "official_documentation",
            "domain": "qa_testing",
            "skills": ["Pytest", "Python"],
            "esco_uris": [],
            "license": "MIT",
            "verification_status": "verified",
        },
    ]


def _write_temp_kb(kb_dir: Path, chunks: list[dict], kb_version: str = "1.1.0") -> str:
    kb_dir.mkdir(parents=True, exist_ok=True)
    chunks_path = kb_dir / "chunks.jsonl"
    with chunks_path.open("w", encoding="utf-8", newline="\n") as fp:
        for ch in chunks:
            fp.write(json.dumps(ch, sort_keys=True) + "\n")
    chunks_sha = hashlib.sha256(chunks_path.read_bytes()).hexdigest()
    meta = {
        "schema_version": "1.0.0",
        "kb_version": kb_version,
        "files": {
            "chunks.jsonl": {"sha256": chunks_sha, "record_count": len(chunks)},
        },
    }
    (kb_dir / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return chunks_sha


def test_embedding_dimensions_normalization_and_validation() -> None:
    enc = _DeterministicStubEncoder()
    chunks = _sample_chunks()
    out = generate_chunk_embeddings(chunks, batch_size=2, model=enc)
    vecs = out["embeddings"]
    assert vecs.shape == (4, EMBEDDING_DIMENSION)
    assert vecs.dtype == np.float32
    norms = np.linalg.norm(vecs, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)
    assert out["chunk_ids"] == [c["chunk_id"] for c in chunks]

    # Invalid dimension / NaN checks
    bad_dim = np.ones((2, 128), dtype=np.float32)
    with pytest.raises(ValueError):
        validate_embeddings(bad_dim)
    bad_nan = vecs.copy()
    bad_nan[0, 0] = np.nan
    with pytest.raises(ValueError):
        validate_embeddings(bad_nan)


def test_index_build_persist_reload_and_search_equivalence(tmp_path: Path) -> None:
    enc = _DeterministicStubEncoder()
    chunks = _sample_chunks()
    kb_dir = tmp_path / "kb"
    idx_dir = tmp_path / "index"
    _write_temp_kb(kb_dir, chunks)

    summary = build_vector_index(kb_dir=kb_dir, index_dir=idx_dir, batch_size=2, model=enc)
    assert summary["vector_count"] == 4
    assert summary["dimension"] == EMBEDDING_DIMENSION

    store_reloaded = load_vector_index(index_dir=idx_dir, kb_dir=kb_dir)
    assert store_reloaded.index.ntotal == 4
    assert [m["chunk_id"] for m in store_reloaded.chunk_mapping] == [c["chunk_id"] for c in chunks]

    q_vec = encode_query("Learn Docker and Kubernetes", model=enc)
    res_1 = store_reloaded.search(q_vec, top_k=2)
    assert res_1[0]["chunk_id"] == "doc_1::chunk_0000"
    assert res_1[0]["source_ref"] == "https://kubernetes.io/docs/home/"
    assert res_1[0]["metadata"]["url_verified"] is True

    # Rebuild from unchanged inputs produces equivalent search results
    idx_dir_2 = tmp_path / "index2"
    build_vector_index(kb_dir=kb_dir, index_dir=idx_dir_2, batch_size=2, model=enc)
    store_2 = load_vector_index(index_dir=idx_dir_2, kb_dir=kb_dir)
    res_2 = store_2.search(q_vec, top_k=2)
    assert [r["chunk_id"] for r in res_1] == [r["chunk_id"] for r in res_2]
    assert np.allclose([r["score"] for r in res_1], [r["score"] for r in res_2], atol=1e-6)


def test_empty_invalid_queries_and_missing_corrupted_index_handling(tmp_path: Path) -> None:
    enc = _DeterministicStubEncoder()
    kb_dir = tmp_path / "kb"
    idx_dir = tmp_path / "index"
    _write_temp_kb(kb_dir, _sample_chunks())

    # Missing index handled gracefully by search_knowledge_base
    missing_res = search_knowledge_base("python", index_dir=idx_dir, kb_dir=kb_dir, model=enc)
    assert missing_res["status"] == "index_missing"
    assert missing_res["results"] == []

    # Empty & invalid queries
    empty_res = search_knowledge_base("   ", index_dir=idx_dir, kb_dir=kb_dir, model=enc)
    assert empty_res["status"] == "empty_query"
    bad_k = search_knowledge_base("python", top_k=0, index_dir=idx_dir, kb_dir=kb_dir, model=enc)
    assert bad_k["status"] == "invalid_top_k"

    # Build then corrupt chunk_mapping.json -> checksum verification must fail
    build_vector_index(kb_dir=kb_dir, index_dir=idx_dir, model=enc)
    (idx_dir / "chunk_mapping.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Checksum verification failed"):
        FAISSVectorStore.load(idx_dir)


def test_stale_index_detection_on_kb_change_and_model_mismatch(tmp_path: Path) -> None:
    enc = _DeterministicStubEncoder()
    chunks = _sample_chunks()
    kb_dir = tmp_path / "kb"
    idx_dir = tmp_path / "index"
    _write_temp_kb(kb_dir, chunks)
    build_vector_index(kb_dir=kb_dir, index_dir=idx_dir, model=enc)

    # Modify KB chunks -> stale index must be detected
    modified = chunks[:-1]
    _write_temp_kb(kb_dir, modified, kb_version="1.1.1")
    with pytest.raises(StaleIndexError, match="stale"):
        load_vector_index(index_dir=idx_dir, kb_dir=kb_dir)

    # Model mismatch must also raise StaleIndexError
    with pytest.raises(StaleIndexError, match="model mismatch"):
        FAISSVectorStore.load(idx_dir, expected_model_name="some-other-model")
    assert DEFAULT_EMBEDDING_MODEL_NAME == "sentence-transformers/all-MiniLM-L6-v2"
