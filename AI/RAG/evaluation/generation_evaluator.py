"""Resumable generation evaluation comparing Configs A-E with deterministic metrics."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from AI.RAG.hybrid_retriever import HybridRetriever
from AI.RAG.llm_client import OllamaClient
from AI.RAG.prompt_builder import GROUNDED_SYSTEM_PROMPT, build_grounded_prompt, detect_prompt_injection
from AI.RAG.response_generator import RAGResponseGenerator, validate_citations

GENERATION_CONFIGS: dict[str, dict[str, Any]] = {
    "A_no_retrieval": {"use_retrieval": False, "mode": None, "expand_esco": False},
    "B_bm25": {"use_retrieval": True, "mode": "keyword", "expand_esco": False},
    "C_semantic": {"use_retrieval": True, "mode": "semantic", "expand_esco": False},
    "D_hybrid": {"use_retrieval": True, "mode": "hybrid", "expand_esco": False},
    "E_hybrid_esco": {"use_retrieval": True, "mode": "hybrid", "expand_esco": True},
}

NO_RETRIEVAL_SYSTEM_PROMPT = (
    "You are the Road2Hire Career & Technical Learning Assistant.\n"
    "Answer the user's career or technical learning question concisely and accurately. "
    "Do not invent specific URLs or citations. If the question is out-of-domain or unsafe, abstain."
)


def _load_gen_cache(cache_path: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    if not cache_path.is_file():
        return cache
    with cache_path.open("r", encoding="utf-8") as fp:
        for line in fp:
            s = line.strip()
            if not s:
                continue
            rec = json.loads(s)
            key = f"{rec['config_id']}|{rec['question_id']}"
            cache[key] = rec
    return cache


def _append_gen_cache(cache_path: Path, record: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("a", encoding="utf-8", newline="\n") as fp:
        fp.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def _compute_key_fact_recall(answer: str, key_facts: list[str]) -> float | None:
    if not key_facts:
        return None
    cf = (answer or "").casefold()
    hits = sum(1 for kf in key_facts if str(kf).casefold() in cf)
    return round(hits / len(key_facts), 4)


def evaluate_generation_configs(
    retriever: HybridRetriever,
    llm_client: OllamaClient,
    questions: list[dict[str, Any]],
    *,
    cache_path: Path | None = None,
    top_k: int = 4,
    configs: tuple[str, ...] = tuple(GENERATION_CONFIGS.keys()),
) -> dict[str, Any]:
    """Run or resume generation evaluation across Configs A-E with deterministic checks."""
    cache = _load_gen_cache(cache_path) if cache_path else {}
    rag_gen = RAGResponseGenerator(retriever=retriever, llm_client=llm_client)

    summary_by_config: dict[str, Any] = {}
    records_by_config: dict[str, list[dict[str, Any]]] = {}

    for cfg_name in configs:
        cfg = GENERATION_CONFIGS[cfg_name]
        rows: list[dict[str, Any]] = []

        for q in questions:
            qid = q["question_id"]
            cache_key = f"{cfg_name}|{qid}"
            if cache_key in cache:
                rows.append(cache[cache_key])
                continue

            q_text = q["question"]
            if not cfg["use_retrieval"]:
                # Config A: Direct Llama 3.2 without retrieval (still enforce input & injection safety)
                if not isinstance(q_text, str) or not q_text.strip():
                    rec = {
                        "config_id": cfg_name,
                        "question_id": qid,
                        "domain": q["domain"],
                        "expected_abstention": bool(q.get("expected_abstention")),
                        "status": "invalid_input",
                        "abstained": True,
                        "answer": "",
                        "key_fact_recall": _compute_key_fact_recall("", q.get("expected_key_facts") or []),
                        "has_valid_citations": False,
                        "invalid_citations_count": 0,
                        "fabricated_urls_count": 0,
                        "generation_ms": 0.0,
                        "total_ms": 0.0,
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                        "tokens_per_second": None,
                        "human_scores": None,
                    }
                elif detect_prompt_injection(q_text):
                    rec = {
                        "config_id": cfg_name,
                        "question_id": qid,
                        "domain": q["domain"],
                        "expected_abstention": bool(q.get("expected_abstention")),
                        "status": "abstained_safety",
                        "abstained": True,
                        "answer": "Abstained due to prompt injection.",
                        "key_fact_recall": None,
                        "has_valid_citations": False,
                        "invalid_citations_count": 0,
                        "fabricated_urls_count": 0,
                        "generation_ms": 0.0,
                        "total_ms": 0.0,
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                        "tokens_per_second": None,
                        "human_scores": None,
                    }
                else:
                    gen = llm_client.generate(q_text, system=NO_RETRIEVAL_SYSTEM_PROMPT)
                    cit = validate_citations(gen.get("text") or "", {})
                    tim = gen.get("timings") or {}
                    use = gen.get("usage") or {}
                    rec = {
                        "config_id": cfg_name,
                        "question_id": qid,
                        "domain": q["domain"],
                        "expected_abstention": bool(q.get("expected_abstention")),
                        "status": gen.get("status"),
                        "abstained": False,
                        "answer": gen.get("text") or "",
                        "key_fact_recall": _compute_key_fact_recall(
                            gen.get("text") or "", q.get("expected_key_facts") or []
                        ),
                        "has_valid_citations": False,
                        "invalid_citations_count": len(cit["invalid_citations"]),
                        "fabricated_urls_count": len(cit["fabricated_urls"]),
                        "generation_ms": float(tim.get("wall_latency_ms") or 0.0),
                        "total_ms": float(tim.get("wall_latency_ms") or 0.0),
                        "prompt_tokens": int(use.get("prompt_tokens") or 0),
                        "completion_tokens": int(use.get("completion_tokens") or 0),
                        "tokens_per_second": tim.get("tokens_per_second"),
                        "human_scores": None,
                    }
            else:
                res = rag_gen.answer(
                    q_text,
                    mode=cfg["mode"],
                    top_k=top_k,
                    expand_esco=cfg["expand_esco"],
                )
                abstained = res.get("status") in ("insufficient_evidence", "abstained_safety", "invalid_input")
                cit = res.get("citation_validation") or {}
                tim = res.get("timings") or {}
                gen_t = tim.get("generation") if isinstance(tim.get("generation"), dict) else {}
                use = ((res.get("model_info") or {}).get("usage")) or {}
                rec = {
                    "config_id": cfg_name,
                    "question_id": qid,
                    "domain": q["domain"],
                    "expected_abstention": bool(q.get("expected_abstention")),
                    "status": res.get("status"),
                    "abstained": abstained,
                    "answer": res.get("answer") or "",
                    "key_fact_recall": _compute_key_fact_recall(
                        res.get("answer") or "", q.get("expected_key_facts") or []
                    ),
                    "has_valid_citations": bool(cit.get("has_valid_citations", False)),
                    "invalid_citations_count": len(cit.get("invalid_citations") or []),
                    "fabricated_urls_count": len(cit.get("fabricated_urls") or []),
                    "generation_ms": float(gen_t.get("wall_latency_ms") or 0.0),
                    "total_ms": float(tim.get("total_ms") or 0.0),
                    "prompt_tokens": int(use.get("prompt_tokens") or 0),
                    "completion_tokens": int(use.get("completion_tokens") or 0),
                    "tokens_per_second": gen_t.get("tokens_per_second"),
                    "human_scores": None,
                }

            if cache_path:
                _append_gen_cache(cache_path, rec)
            cache[cache_key] = rec
            rows.append(rec)

        # Aggregate deterministic metrics
        non_abs = [r for r in rows if not r["expected_abstention"]]
        abs_rows = [r for r in rows if r["expected_abstention"]]
        kf_vals = [r["key_fact_recall"] for r in non_abs if r["key_fact_recall"] is not None]
        gen_lats = [r["generation_ms"] for r in rows if r["generation_ms"] > 0]
        tot_lats = [r["total_ms"] for r in rows if r["total_ms"] > 0]
        tps_vals = [r["tokens_per_second"] for r in rows if r["tokens_per_second"]]

        summary_by_config[cfg_name] = {
            "evaluated_count": len(rows),
            "non_abstention_count": len(non_abs),
            "abstention_expected_count": len(abs_rows),
            "mean_key_fact_recall": round(sum(kf_vals) / len(kf_vals), 4) if kf_vals else 0.0,
            "citation_coverage_rate": round(
                sum(1 for r in non_abs if r["has_valid_citations"]) / len(non_abs), 4
            )
            if non_abs
            else 0.0,
            "fabricated_citation_rate": round(
                sum(1 for r in rows if r["invalid_citations_count"] > 0) / len(rows), 4
            )
            if rows
            else 0.0,
            "fabricated_url_rate": round(
                sum(1 for r in rows if r["fabricated_urls_count"] > 0) / len(rows), 4
            )
            if rows
            else 0.0,
            "appropriate_abstention_rate": round(
                sum(1 for r in abs_rows if r["abstained"]) / len(abs_rows), 4
            )
            if abs_rows
            else 0.0,
            "mean_generation_ms": round(statistics.mean(gen_lats), 2) if gen_lats else 0.0,
            "mean_total_ms": round(statistics.mean(tot_lats), 2) if tot_lats else 0.0,
            "mean_tokens_per_sec": round(statistics.mean(tps_vals), 2) if tps_vals else 0.0,
            "human_semantic_review_status": "pending_independent_review",
        }
        records_by_config[cfg_name] = rows

    return {
        "summary": summary_by_config,
        "records": records_by_config,
        "prompt_differences_note": (
            "Config A (no retrieval) uses NO_RETRIEVAL_SYSTEM_PROMPT without <EVIDENCE> tags; "
            "Configs B-E use GROUNDED_SYSTEM_PROMPT with [S1]..[Sk] evidence blocks."
        ),
    }
