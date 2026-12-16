"""IR metrics (Precision@K, Recall@K, MRR, nDCG@K, HitRate@K) and retrieval evaluator."""

from __future__ import annotations

import math
import random
import statistics
from typing import Any

from AI.RAG.hybrid_retriever import HybridRetriever


def precision_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    if k <= 0:
        return 0.0
    top = retrieved_ids[:k]
    if not top:
        return 0.0
    hits = sum(1 for rid in top if rid in relevant_ids)
    return hits / k


def recall_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float | None:
    if not relevant_ids or k <= 0:
        return None
    top = retrieved_ids[:k]
    hits = sum(1 for rid in top if rid in relevant_ids)
    return hits / len(relevant_ids)


def hit_rate_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float | None:
    if not relevant_ids or k <= 0:
        return None
    return 1.0 if any(rid in relevant_ids for rid in retrieved_ids[:k]) else 0.0


def reciprocal_rank(retrieved_ids: list[str], relevant_ids: set[str]) -> float | None:
    if not relevant_ids:
        return None
    for rank, rid in enumerate(retrieved_ids, start=1):
        if rid in relevant_ids:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float | None:
    if not relevant_ids or k <= 0:
        return None
    dcg = 0.0
    for rank, rid in enumerate(retrieved_ids[:k], start=1):
        if rid in relevant_ids:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(relevant_ids), k)
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def bootstrap_ci(
    values_a: list[float],
    values_b: list[float] | None = None,
    *,
    n_resamples: int = 1000,
    seed: int = 42,
) -> dict[str, float]:
    """Compute 95% bootstrap CI for mean(values_a) or paired mean(values_a - values_b)."""
    if not values_a:
        return {"mean": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    diffs = (
        [a - b for a, b in zip(values_a, values_b)]
        if values_b is not None
        else list(values_a)
    )
    rng = random.Random(seed)
    n = len(diffs)
    means: list[float] = []
    for _ in range(n_resamples):
        sample = [diffs[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    return {
        "mean": round(sum(diffs) / n, 4),
        "ci_low": round(means[int(0.025 * n_resamples)], 4),
        "ci_high": round(means[int(0.975 * n_resamples)], 4),
    }


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def evaluate_retrieval_mode(
    retriever: HybridRetriever,
    questions: list[dict[str, Any]],
    *,
    mode: str,
    expand_esco: bool = False,
    ks: tuple[int, ...] = (1, 3, 5, 10),
    candidate_k: int = 25,
    k_rrf: int = 60,
    min_semantic_score: float = 0.28,
) -> dict[str, Any]:
    """Evaluate a retrieval configuration on a benchmark question list."""
    max_k = max(ks)
    per_query: list[dict[str, Any]] = []
    latencies: list[float] = []

    chunk_metrics: dict[str, list[float]] = {f"p@{k}": [] for k in ks}
    chunk_metrics.update({f"r@{k}": [] for k in ks})
    chunk_metrics.update({f"hit@{k}": [] for k in ks})
    chunk_metrics.update({f"ndcg@{k}": [] for k in ks})
    chunk_metrics["mrr"] = []

    doc_metrics: dict[str, list[float]] = {f"r@{k}": [] for k in ks}
    doc_metrics.update({f"hit@{k}": [] for k in ks})
    doc_metrics["mrr"] = []

    abstention_expected = 0
    abstention_correct = 0
    non_abstention_total = 0
    incorrect_abstentions = 0

    for q in questions:
        qid = q["question_id"]
        res = retriever.retrieve(
            q["question"],
            mode=mode,
            top_k=max_k,
            candidate_k=candidate_k,
            k_rrf=k_rrf,
            expand_esco=expand_esco,
            min_semantic_score=min_semantic_score,
        )
        lat = float(res.get("latency_ms") or 0.0)
        latencies.append(lat)

        abstained = (res.get("status") in ("insufficient_evidence", "empty_query", "invalid_input")) or (
            not res.get("sufficient_evidence", False)
        )
        if q.get("expected_abstention"):
            abstention_expected += 1
            if abstained:
                abstention_correct += 1
        else:
            non_abstention_total += 1
            if abstained:
                incorrect_abstentions += 1

        results = res.get("results") or []
        ret_chunks = [str(r.get("chunk_id") or "") for r in results]
        # Deduplicate doc_ids preserving rank order
        ret_docs = list(dict.fromkeys(str(r.get("doc_id") or "") for r in results if r.get("doc_id")))

        rel_chunks = set(q.get("relevant_chunk_ids") or [])
        rel_docs = set(q.get("relevant_doc_ids") or [])

        q_entry: dict[str, Any] = {
            "question_id": qid,
            "domain": q["domain"],
            "category": q["category"],
            "latency_ms": lat,
            "abstained": abstained,
            "expected_abstention": bool(q.get("expected_abstention")),
            "has_judgments": bool(rel_chunks),
            "top_retrieved_titles": [r.get("title") for r in results[:3]],
        }

        if rel_chunks:
            rr_c = reciprocal_rank(ret_chunks, rel_chunks)
            assert rr_c is not None
            chunk_metrics["mrr"].append(rr_c)
            q_entry["chunk_mrr"] = round(rr_c, 4)

            for k in ks:
                pk = precision_at_k(ret_chunks, rel_chunks, k)
                rk = recall_at_k(ret_chunks, rel_chunks, k)
                hk = hit_rate_at_k(ret_chunks, rel_chunks, k)
                nk = ndcg_at_k(ret_chunks, rel_chunks, k)
                chunk_metrics[f"p@{k}"].append(pk)
                if rk is not None:
                    chunk_metrics[f"r@{k}"].append(rk)
                if hk is not None:
                    chunk_metrics[f"hit@{k}"].append(hk)
                if nk is not None:
                    chunk_metrics[f"ndcg@{k}"].append(nk)
                q_entry[f"chunk_r@{k}"] = round(rk or 0.0, 4)

        if rel_docs:
            rr_d = reciprocal_rank(ret_docs, rel_docs)
            assert rr_d is not None
            doc_metrics["mrr"].append(rr_d)
            q_entry["doc_mrr"] = round(rr_d, 4)
            for k in ks:
                rk_d = recall_at_k(ret_docs, rel_docs, k)
                hk_d = hit_rate_at_k(ret_docs, rel_docs, k)
                if rk_d is not None:
                    doc_metrics[f"r@{k}"].append(rk_d)
                if hk_d is not None:
                    doc_metrics[f"hit@{k}"].append(hk_d)

        per_query.append(q_entry)

    def _agg(d: dict[str, list[float]]) -> dict[str, float]:
        return {k: round(sum(v) / len(v), 4) if v else 0.0 for k, v in d.items()}

    # Domain breakdown on judged queries
    by_domain: dict[str, dict[str, Any]] = {}
    for dom in sorted({q["domain"] for q in per_query}):
        dom_rows = [r for r in per_query if r["domain"] == dom and r["has_judgments"]]
        if dom_rows:
            by_domain[dom] = {
                "count": len(dom_rows),
                "chunk_mrr": round(sum(r.get("chunk_mrr", 0.0) for r in dom_rows) / len(dom_rows), 4),
                "chunk_r@5": round(sum(r.get("chunk_r@5", 0.0) for r in dom_rows) / len(dom_rows), 4),
                "doc_mrr": round(sum(r.get("doc_mrr", 0.0) for r in dom_rows) / len(dom_rows), 4),
            }

    sorted_lats = sorted(latencies)
    return {
        "config": {
            "mode": mode,
            "expand_esco": expand_esco,
            "candidate_k": candidate_k,
            "k_rrf": k_rrf,
            "min_semantic_score": min_semantic_score,
        },
        "judged_query_count": len(chunk_metrics["mrr"]),
        "chunk_level": _agg(chunk_metrics),
        "document_level": _agg(doc_metrics),
        "abstention": {
            "expected_count": abstention_expected,
            "correct_count": abstention_correct,
            "correct_rate": round(abstention_correct / abstention_expected, 4) if abstention_expected else 0.0,
            "non_abstention_count": non_abstention_total,
            "incorrect_abstention_count": incorrect_abstentions,
            "incorrect_rate": round(incorrect_abstentions / non_abstention_total, 4) if non_abstention_total else 0.0,
        },
        "latency_ms": {
            "mean": round(statistics.mean(sorted_lats), 2) if sorted_lats else 0.0,
            "median": round(statistics.median(sorted_lats), 2) if sorted_lats else 0.0,
            "p95": round(_percentile(sorted_lats, 95), 2),
        },
        "by_domain": by_domain,
        "per_query": per_query,
        "raw_chunk_mrr_list": chunk_metrics["mrr"],
        "raw_chunk_r5_list": chunk_metrics.get("r@5", []),
    }


def compare_retrieval_configs(
    retriever: HybridRetriever,
    questions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare BM25, Semantic, Hybrid, and Hybrid+ESCO configurations."""
    configs = [
        ("bm25", {"mode": "keyword", "expand_esco": False}),
        ("semantic", {"mode": "semantic", "expand_esco": False}),
        ("hybrid", {"mode": "hybrid", "expand_esco": False}),
        ("hybrid_esco", {"mode": "hybrid", "expand_esco": True}),
    ]
    reports: dict[str, Any] = {}
    for name, kw in configs:
        reports[name] = evaluate_retrieval_mode(retriever, questions, **kw)

    # Paired bootstrap CI comparing hybrid vs semantic & hybrid_esco vs hybrid on chunk MRR
    comparisons: dict[str, Any] = {}
    if reports["hybrid"]["raw_chunk_mrr_list"] and reports["semantic"]["raw_chunk_mrr_list"]:
        comparisons["hybrid_minus_semantic_mrr"] = bootstrap_ci(
            reports["hybrid"]["raw_chunk_mrr_list"],
            reports["semantic"]["raw_chunk_mrr_list"],
        )
    if reports["hybrid_esco"]["raw_chunk_mrr_list"] and reports["hybrid"]["raw_chunk_mrr_list"]:
        comparisons["hybrid_esco_minus_hybrid_mrr"] = bootstrap_ci(
            reports["hybrid_esco"]["raw_chunk_mrr_list"],
            reports["hybrid"]["raw_chunk_mrr_list"],
        )

    # Identify ESCO expansion gains and regressions
    esco_gains: list[dict[str, Any]] = []
    esco_harms: list[dict[str, Any]] = []
    for h_q, e_q in zip(reports["hybrid"]["per_query"], reports["hybrid_esco"]["per_query"]):
        if not h_q["has_judgments"]:
            continue
        diff = round(e_q.get("chunk_mrr", 0.0) - h_q.get("chunk_mrr", 0.0), 4)
        if diff > 0:
            esco_gains.append({"question_id": h_q["question_id"], "delta_mrr": diff})
        elif diff < 0:
            esco_harms.append({"question_id": h_q["question_id"], "delta_mrr": diff})

    return {
        "configs": reports,
        "paired_bootstrap_ci": comparisons,
        "esco_expansion_gains": esco_gains[:10],
        "esco_expansion_harms": esco_harms[:10],
        "esco_gain_count": len(esco_gains),
        "esco_harm_count": len(esco_harms),
    }
