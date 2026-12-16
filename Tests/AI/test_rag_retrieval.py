"""Automated tests for Phase 13 Hybrid Retrieval Engine (BM25 + FAISS RRF)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import numpy as np

from AI.RAG import (
    EMBEDDING_DIMENSION,
    BM25KeywordRetriever,
    FAISSVectorStore,
    HybridRetriever,
    matches_metadata_filters,
    process_query,
    reciprocal_rank_fusion,
    tokenize_technical_text,
)


class _StubEncoder:
    """Fast deterministic 384-d encoder for unit tests."""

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
            if "docker" in cf or "kubernetes" in cf:
                vecs[i, 0] += 3.0
            if "python" in cf or "fastapi" in cf:
                vecs[i, 1] += 3.0
            if "c++" in cf or "c#" in cf:
                vecs[i, 2] += 3.0
            if "ci/cd" in cf or ".net" in cf:
                vecs[i, 3] += 3.0
            if "terraform" in cf:
                vecs[i, 4] += 3.0
            digest = hashlib.sha256(cf.encode("utf-8")).digest()
            for b in range(16):
                vecs[i, 16 + b] = (digest[b] / 255.0) + 0.05
        if normalize_embeddings:
            norms = np.linalg.norm(vecs, axis=1, keepdims=True)
            vecs = (vecs / norms).astype(np.float32)
        return vecs


def _sample_chunks() -> list[dict]:
    return [
        {
            "chunk_id": "doc_dk::chunk_0000",
            "doc_id": "doc_dk",
            "chunk_index": 0,
            "token_count": 20,
            "title": "Docker and Kubernetes Guide",
            "text": "Learn Docker containers and Kubernetes deployments.",
            "source_name": "CNCF",
            "source_ref": "https://kubernetes.io/docs/home/",
            "source_type": "official_documentation",
            "domain": "cloud_devops",
            "skills": ["Docker", "Kubernetes"],
            "esco_uris": ["http://data.europa.eu/esco/skill/k8s"],
            "license": "CC-BY-4.0",
            "verification_status": "verified",
            "metadata": {"content_origin": "external_official"},
        },
        {
            "chunk_id": "doc_py::chunk_0000",
            "doc_id": "doc_py",
            "chunk_index": 0,
            "token_count": 18,
            "title": "Python FastAPI Tutorial",
            "text": "Build REST APIs in Python with FastAPI.",
            "source_name": "FastAPI",
            "source_ref": "https://fastapi.tiangolo.com/",
            "source_type": "learning_resource",
            "domain": "software_development",
            "skills": ["Python", "FastAPI"],
            "esco_uris": ["http://data.europa.eu/esco/skill/py"],
            "license": "MIT",
            "verification_status": "verified",
            "metadata": {"content_origin": "external_free_resource"},
        },
        {
            "chunk_id": "doc_cpp::chunk_0000",
            "doc_id": "doc_cpp",
            "chunk_index": 0,
            "token_count": 16,
            "title": "C++ and C# Systems Programming",
            "text": "Learn C++, C#, .NET, Node.js, and CI/CD pipelines.",
            "source_name": "Road2Hire",
            "source_ref": "road2hire://projects/sw/cpp",
            "source_type": "project_recommendation",
            "domain": "software_development",
            "skills": ["C++", "C#", ".NET", "Node.js", "CI/CD"],
            "esco_uris": [],
            "license": "Road2Hire Curated / ESCO-Derived (CC-BY-4.0)",
            "verification_status": "verified",
            "metadata": {"content_origin": "synthesized_guidance"},
        },
        {
            "chunk_id": "doc_tf::chunk_0000",
            "doc_id": "doc_tf",
            "chunk_index": 0,
            "token_count": 14,
            "title": "Terraform Infrastructure as Code",
            "text": "Provision AWS infrastructure with Terraform modules.",
            "source_name": "HashiCorp",
            "source_ref": "https://developer.hashicorp.com/terraform/docs",
            "source_type": "official_documentation",
            "domain": "cloud_devops",
            "skills": ["Terraform", "AWS"],
            "esco_uris": [],
            "license": "MPL-2.0",
            "verification_status": "verified",
            "metadata": {"content_origin": "external_official"},
        },
        {
            "chunk_id": "doc_unverified::chunk_0000",
            "doc_id": "doc_unverified",
            "chunk_index": 0,
            "token_count": 12,
            "title": "Unverified Docker Blog",
            "text": "Docker blog post.",
            "source_name": "Unknown",
            "source_ref": "https://example.com/unverified",
            "source_type": "learning_resource",
            "domain": "cloud_devops",
            "skills": ["Docker"],
            "esco_uris": [],
            "license": "Unknown",
            "verification_status": "unverified",
        },
    ]


def test_technical_term_tokenization_preserves_special_tokens() -> None:
    tokens = tokenize_technical_text("Experience with C++, C#, CI/CD, .NET, Node.js, C, and R.")
    assert {"c++", "c#", "ci/cd", ".net", "node.js", "c", "r"} <= set(tokens)
    assert "with" not in tokens
    assert "and" not in tokens


def test_bm25_keyword_retrieval_and_no_zero_score_docs() -> None:
    chunks = _sample_chunks()[:3]
    bm25 = BM25KeywordRetriever(chunks)
    hits = bm25.search("C++ and C# .NET CI/CD", top_k=5)
    assert len(hits) >= 1
    assert hits[0]["chunk_id"] == "doc_cpp::chunk_0000"
    assert all(h["bm25_score"] > 0.0 for h in hits)

    assert bm25.search("   ", top_k=5) == []
    assert bm25.search("xylophone", top_k=5) == []


def test_reciprocal_rank_fusion_dedup_and_deterministic_ties() -> None:
    sem = [
        {"chunk_id": "c_b", "rank": 1, "score": 0.8},
        {"chunk_id": "c_a", "rank": 2, "score": 0.8},
    ]
    kw = [
        {"chunk_id": "c_a", "rank": 1, "bm25_score": 10.0},
        {"chunk_id": "c_b", "rank": 2, "bm25_score": 10.0},
    ]
    fused = reciprocal_rank_fusion(sem, kw, k_rrf=60, top_k=5)
    assert len(fused) == 2
    assert {r["chunk_id"] for r in fused} == {"c_a", "c_b"}
    # Exact RRF, semantic, and bm25 tie -> deterministic lexicographical chunk_id order ('c_a' < 'c_b')
    assert [r["chunk_id"] for r in fused] == ["c_a", "c_b"]
    assert fused[0]["retrieval_sources"] == ["semantic", "keyword"]


def test_hybrid_retriever_modes_filtering_and_source_preservation() -> None:
    enc = _StubEncoder()
    chunks = _sample_chunks()
    vecs = enc.encode([f"{c['title']}: {c['text']}" for c in chunks])
    vstore = FAISSVectorStore.build(
        chunks,
        vecs,
        kb_version="1.1.0",
        kb_chunks_sha256="abc",
        embedding_model_config={"model_name": "stub", "dimension": EMBEDDING_DIMENSION},
    )
    bm25 = BM25KeywordRetriever(chunks)
    retriever = HybridRetriever(vector_store=vstore, keyword_retriever=bm25, model=enc)

    # Unverified records must never be retrieved
    for mode in ("semantic", "keyword", "hybrid"):
        res = retriever.retrieve("Docker", mode=mode, top_k=5)
        assert res["status"] == "success"
        assert all(r["verification_status"] == "verified" for r in res["results"])
        assert all(r["chunk_id"] != "doc_unverified::chunk_0000" for r in res["results"])

    # Metadata filter with small candidate_k=1 still finds deep filtered item (no silent drop!)
    filtered = retriever.retrieve(
        "Docker Python C++",
        mode="hybrid",
        top_k=2,
        candidate_k=1,
        filters={"source_type": "project_recommendation", "domain": "software_development"},
    )
    assert filtered["status"] == "success"
    assert len(filtered["results"]) == 1
    hit = filtered["results"][0]
    assert hit["chunk_id"] == "doc_cpp::chunk_0000"
    assert hit["source_ref"] == "road2hire://projects/sw/cpp"
    assert hit["doc_id"] == "doc_cpp"
    assert matches_metadata_filters(hit, {"content_origin": "synthesized_guidance"})


def test_esco_query_expansion_bounded_and_java_javascript_distinct() -> None:
    fake_tax = SimpleNamespace(
        find_skill=lambda name: SimpleNamespace(
            concept_uri="http://data.europa.eu/esco/skill/java",
            preferred_label="Java (computer programming)",
        )
        if name.casefold() == "java"
        else None,
        skill_relations={
            "http://data.europa.eu/esco/skill/java": [
                {"related_uri": "http://data.europa.eu/esco/skill/js", "relation_type": "related"},
                {"related_uri": "http://data.europa.eu/esco/skill/spring", "relation_type": "related"},
            ]
        },
        skills={
            "http://data.europa.eu/esco/skill/js": SimpleNamespace(preferred_label="JavaScript"),
            "http://data.europa.eu/esco/skill/spring": SimpleNamespace(preferred_label="Spring Framework"),
        },
    )
    q_res = process_query("Learn Java", expand_esco=True, taxonomy=fake_tax)
    assert q_res["original_query"] == "Learn Java"
    terms = [e["expansion_term"] for e in q_res["applied_expansions"]]
    assert "Java (computer programming)" in terms
    assert "Spring Framework" in terms
    assert "JavaScript" not in terms


def test_empty_irrelevant_and_unavailable_retriever_handling() -> None:
    enc = _StubEncoder()
    chunks = _sample_chunks()[:3]
    bm25 = BM25KeywordRetriever(chunks)

    # Missing FAISS vector_store in hybrid mode gracefully falls back to keyword
    kw_only_fallback = HybridRetriever(vector_store=None, keyword_retriever=bm25, model=enc)
    res_fb = kw_only_fallback.retrieve("Docker", mode="hybrid", top_k=2)
    assert res_fb["status"] == "success"
    assert any("unavailable" in w.casefold() for w in res_fb["warnings"])

    # Empty & irrelevant queries
    assert kw_only_fallback.retrieve("   ", mode="hybrid")["status"] == "empty_query"
    irrel = kw_only_fallback.retrieve("sourdough pizza crust", mode="hybrid")
    assert irrel["status"] == "insufficient_evidence"
    assert irrel["sufficient_evidence"] is False

    # Both unavailable
    empty_ret = HybridRetriever(vector_store=None, keyword_retriever=None)
    assert empty_ret.retrieve("Python", mode="hybrid")["status"] == "retriever_unavailable"
