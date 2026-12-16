"""Hybrid retrieval engine combining FAISS semantic search and BM25 via RRF."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from AI.RAG.index_builder import DEFAULT_INDEX_DIR, load_kb_chunks, load_vector_index
from AI.RAG.keyword_retriever import BM25KeywordRetriever
from AI.RAG.knowledge_base_builder import DEFAULT_KB_OUTPUT_DIR
from AI.RAG.query_processor import process_query
from AI.RAG.vector_store import FAISSVectorStore

DEFAULT_RRF_K = 60
DEFAULT_SEMANTIC_MIN_SCORE = 0.28
VALID_RETRIEVAL_MODES: frozenset[str] = frozenset({"hybrid", "semantic", "keyword"})


def _to_cf_set(val: str | list[str] | tuple[str, ...] | set[str] | None) -> set[str] | None:
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip().casefold()
        return {s} if s else None
    out = {str(x).strip().casefold() for x in val if str(x).strip()}
    return out or None


def matches_metadata_filters(record: dict[str, Any], filters: dict[str, Any] | None = None) -> bool:
    """Return True if record is verified and satisfies all active metadata filters."""
    if record.get("verification_status") != "verified":
        return False
    if not filters:
        return True

    ver_filter = _to_cf_set(filters.get("verification_status"))
    if ver_filter is not None and str(record.get("verification_status") or "").casefold() not in ver_filter:
        return False

    dom_filter = _to_cf_set(filters.get("domain"))
    if dom_filter is not None and str(record.get("domain") or "").casefold() not in dom_filter:
        return False

    st_filter = _to_cf_set(filters.get("source_type"))
    if st_filter is not None and str(record.get("source_type") or "").casefold() not in st_filter:
        return False

    skill_filter = _to_cf_set(filters.get("skills"))
    if skill_filter is not None:
        rec_skills = {str(s).strip().casefold() for s in (record.get("skills") or [])}
        if not (rec_skills & skill_filter):
            return False

    uri_filter = _to_cf_set(filters.get("esco_uris"))
    if uri_filter is not None:
        rec_uris = {str(u).strip().casefold() for u in (record.get("esco_uris") or [])}
        if not (rec_uris & uri_filter):
            return False

    origin_filter = _to_cf_set(filters.get("content_origin"))
    if origin_filter is not None:
        origin = str((record.get("metadata") or {}).get("content_origin") or "").casefold()
        if origin not in origin_filter:
            return False

    return True


def reciprocal_rank_fusion(
    semantic_results: list[dict[str, Any]],
    keyword_results: list[dict[str, Any]],
    *,
    k_rrf: int = DEFAULT_RRF_K,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Fuse ranked semantic and keyword lists via Reciprocal Rank Fusion (deduplicated by chunk_id)."""
    if k_rrf <= 0:
        raise ValueError("k_rrf must be positive.")
    if top_k <= 0:
        raise ValueError("top_k must be positive.")

    fused: dict[str, dict[str, Any]] = {}

    for item in semantic_results:
        cid = str(item.get("chunk_id") or "")
        if not cid:
            continue
        rank = int(item["rank"])
        entry = fused.setdefault(cid, dict(item))
        entry["rrf_score"] = entry.get("rrf_score", 0.0) + (1.0 / (k_rrf + rank))
        entry["semantic_score"] = item.get("score")
        entry["semantic_rank"] = rank
        sources = entry.setdefault("retrieval_sources", [])
        if "semantic" not in sources:
            sources.append("semantic")

    for item in keyword_results:
        cid = str(item.get("chunk_id") or "")
        if not cid:
            continue
        rank = int(item["rank"])
        entry = fused.setdefault(cid, dict(item))
        entry["rrf_score"] = entry.get("rrf_score", 0.0) + (1.0 / (k_rrf + rank))
        entry["bm25_score"] = item.get("bm25_score")
        entry["bm25_rank"] = rank
        sources = entry.setdefault("retrieval_sources", [])
        if "keyword" not in sources:
            sources.append("keyword")

    ordered = sorted(
        fused.values(),
        key=lambda r: (
            -float(r.get("rrf_score") or 0.0),
            -float(r.get("semantic_score") or 0.0),
            -float(r.get("bm25_score") or 0.0),
            str(r.get("chunk_id") or ""),
        ),
    )

    final: list[dict[str, Any]] = []
    for final_rank, rec in enumerate(ordered[:top_k], start=1):
        rec.pop("score", None)
        rec["rank"] = final_rank
        rec["rrf_score"] = round(float(rec["rrf_score"]), 8)
        rec.setdefault("semantic_score", None)
        rec.setdefault("semantic_rank", None)
        rec.setdefault("bm25_score", None)
        rec.setdefault("bm25_rank", None)
        final.append(rec)
    return final


class HybridRetriever:
    """Unified semantic, BM25 keyword, and RRF hybrid retriever with metadata filtering."""

    def __init__(
        self,
        *,
        vector_store: FAISSVectorStore | None = None,
        keyword_retriever: BM25KeywordRetriever | None = None,
        taxonomy: Any = None,
        graph: Any = None,
        model: Any = None,
    ) -> None:
        self.vector_store = vector_store
        self.keyword_retriever = keyword_retriever
        self.taxonomy = taxonomy
        self.graph = graph
        self.model = model

    def retrieve(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        top_k: int = 5,
        candidate_k: int = 25,
        k_rrf: int = DEFAULT_RRF_K,
        expand_esco: bool = False,
        filters: dict[str, Any] | None = None,
        min_semantic_score: float = DEFAULT_SEMANTIC_MIN_SCORE,
    ) -> dict[str, Any]:
        """Execute semantic, keyword, or RRF hybrid retrieval with reliability checks."""
        if mode not in VALID_RETRIEVAL_MODES:
            return {
                "status": "invalid_input",
                "mode": mode,
                "query": query,
                "results": [],
                "sufficient_evidence": False,
                "warnings": [f"Unsupported retrieval mode {mode!r}; expected one of {sorted(VALID_RETRIEVAL_MODES)}."],
            }
        if not isinstance(top_k, int) or top_k <= 0 or not isinstance(candidate_k, int) or candidate_k <= 0:
            return {
                "status": "invalid_input",
                "mode": mode,
                "query": query,
                "results": [],
                "sufficient_evidence": False,
                "warnings": ["top_k and candidate_k must be positive integers."],
            }
        if not isinstance(query, str) or not query.strip():
            return {
                "status": "empty_query",
                "mode": mode,
                "query": query,
                "results": [],
                "sufficient_evidence": False,
                "warnings": ["Query is empty or whitespace-only."],
            }

        t0 = time.perf_counter()
        warnings: list[str] = []

        use_semantic = mode in ("hybrid", "semantic")
        use_keyword = mode in ("hybrid", "keyword")

        if use_semantic and self.vector_store is None:
            warnings.append("FAISS vector_store unavailable; semantic retrieval skipped.")
            use_semantic = False
        if use_keyword and self.keyword_retriever is None:
            warnings.append("BM25 keyword_retriever unavailable; keyword retrieval skipped.")
            use_keyword = False

        if not use_semantic and not use_keyword:
            return {
                "status": "retriever_unavailable",
                "mode": mode,
                "query": query,
                "results": [],
                "sufficient_evidence": False,
                "warnings": warnings or ["No retrieval backend is available."],
            }

        q_info = process_query(
            query,
            expand_esco=expand_esco,
            taxonomy=self.taxonomy,
            graph=self.graph,
        )
        effective_query = q_info["expanded_query"]

        sem_results: list[dict[str, Any]] = []
        kw_results: list[dict[str, Any]] = []

        if use_semantic and self.vector_store is not None:
            # Widen FAISS candidate depth when metadata filters are active so matching items aren't dropped
            depth = max(candidate_k, top_k)
            if filters:
                depth = max(depth, self.vector_store.index.ntotal)
            raw_sem = self.vector_store.search_text(effective_query, top_k=depth, model=self.model)
            filtered_sem = [r for r in raw_sem if matches_metadata_filters(r, filters)]
            for idx, r in enumerate(filtered_sem[: max(candidate_k, top_k)], start=1):
                r_copy = dict(r)
                r_copy["rank"] = idx
                sem_results.append(r_copy)

        if use_keyword and self.keyword_retriever is not None:
            allowed_idx: list[int] | None = None
            if filters:
                allowed_idx = [
                    i
                    for i, ch in enumerate(self.keyword_retriever.chunks)
                    if matches_metadata_filters(ch, filters)
                ]
            else:
                allowed_idx = [
                    i
                    for i, ch in enumerate(self.keyword_retriever.chunks)
                    if ch.get("verification_status") == "verified"
                ]
            kw_results = self.keyword_retriever.search(
                effective_query,
                top_k=max(candidate_k, top_k),
                allowed_indices=allowed_idx,
            )

        if use_semantic and use_keyword:
            results = reciprocal_rank_fusion(sem_results, kw_results, k_rrf=k_rrf, top_k=top_k)
        elif use_semantic:
            results = []
            for idx, r in enumerate(sem_results[:top_k], start=1):
                rec = dict(r)
                rec["semantic_score"] = rec.pop("score", None)
                rec["semantic_rank"] = idx
                rec["bm25_score"] = None
                rec["bm25_rank"] = None
                rec["rrf_score"] = None
                rec["retrieval_sources"] = ["semantic"]
                rec["rank"] = idx
                results.append(rec)
        else:
            results = []
            for idx, r in enumerate(kw_results[:top_k], start=1):
                rec = dict(r)
                rec["semantic_score"] = None
                rec["semantic_rank"] = None
                rec["bm25_rank"] = idx
                rec["rrf_score"] = None
                rec["retrieval_sources"] = ["keyword"]
                rec["rank"] = idx
                results.append(rec)

        max_sem = max((float(r["semantic_score"]) for r in results if r.get("semantic_score") is not None), default=0.0)
        max_bm25 = max((float(r["bm25_score"]) for r in results if r.get("bm25_score") is not None), default=0.0)
        has_dual_support = any(len(r.get("retrieval_sources") or []) >= 2 for r in results)

        if use_semantic and use_keyword:
            sufficient = bool(results) and max_sem >= min_semantic_score
        elif use_semantic:
            sufficient = bool(results) and max_sem >= min_semantic_score
        else:
            corpus_size = len(self.keyword_retriever.chunks) if self.keyword_retriever else 0
            bm25_floor = 10.0 if corpus_size >= 50 else 0.0
            sufficient = bool(results) and max_bm25 > bm25_floor
        status = "success" if sufficient else "insufficient_evidence"
        if not sufficient:
            warnings.append(
                "No sufficiently relevant verified evidence matched the query and active filters."
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "status": status,
            "mode": mode,
            "sufficient_evidence": sufficient,
            "query_info": q_info,
            "filters": filters or {},
            "top_k": top_k,
            "result_count": len(results),
            "latency_ms": latency_ms,
            "score_disclaimer": (
                "RRF and BM25 scores are uncalibrated rank/relevance scores, not probability confidences."
            ),
            "warnings": warnings,
            "results": results,
        }


def create_hybrid_retriever(
    *,
    index_dir: Path | str = DEFAULT_INDEX_DIR,
    kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
    load_semantic: bool = True,
    load_keyword: bool = True,
    taxonomy: Any = None,
    graph: Any = None,
    model: Any = None,
) -> HybridRetriever:
    """Create a HybridRetriever from persisted FAISS index and/or KB chunks."""
    vstore: FAISSVectorStore | None = None
    kw: BM25KeywordRetriever | None = None
    chunks_for_bm25: list[dict[str, Any]] | None = None

    if load_semantic:
        try:
            vstore = load_vector_index(index_dir=index_dir, kb_dir=kb_dir)
            chunks_for_bm25 = vstore.chunk_mapping
        except Exception:
            vstore = None

    if load_keyword:
        if chunks_for_bm25 is None:
            try:
                chunks_for_bm25, _, _ = load_kb_chunks(kb_dir)
            except Exception:
                chunks_for_bm25 = None
        if chunks_for_bm25:
            kw = BM25KeywordRetriever(chunks_for_bm25)

    return HybridRetriever(
        vector_store=vstore,
        keyword_retriever=kw,
        taxonomy=taxonomy,
        graph=graph,
        model=model,
    )


def retrieve_knowledge(
    query: str,
    *,
    mode: str = "hybrid",
    top_k: int = 5,
    expand_esco: bool = False,
    filters: dict[str, Any] | None = None,
    retriever: HybridRetriever | None = None,
) -> dict[str, Any]:
    """Convenience entry point for hybrid knowledge retrieval."""
    active = retriever if retriever is not None else create_hybrid_retriever()
    return active.retrieve(
        query,
        mode=mode,
        top_k=top_k,
        expand_esco=expand_esco,
        filters=filters,
    )
