"""CLI & Python runner for Phase 16 RAG evaluation, dev optimization, and ablations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from AI.RAG.career_assistant import PersonalizedCareerAssistant
from AI.RAG.evaluation.benchmark_builder import (
    DEFAULT_EVAL_DIR,
    build_evaluation_benchmark,
    load_benchmark_questions,
)
from AI.RAG.evaluation.generation_evaluator import evaluate_generation_configs
from AI.RAG.evaluation.performance_benchmark import run_performance_benchmark
from AI.RAG.evaluation.personalization_evaluator import evaluate_personalization
from AI.RAG.evaluation.retrieval_evaluator import compare_retrieval_configs, evaluate_retrieval_mode
from AI.RAG.evaluation.safety_evaluator import evaluate_safety_and_reliability
from AI.RAG.hybrid_retriever import HybridRetriever, create_hybrid_retriever
from AI.RAG.index_builder import DEFAULT_INDEX_DIR
from AI.RAG.llm_client import OllamaClient


def run_dev_optimization(
    retriever: HybridRetriever,
    dev_questions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Controlled parameter search strictly on the 30% development split."""
    candidates = [
        {"name": "baseline_hybrid_k60_c25_sem0.28", "mode": "hybrid", "expand_esco": False, "k_rrf": 60, "candidate_k": 25, "min_semantic_score": 0.28},
        {"name": "hybrid_k40_c40_sem0.28", "mode": "hybrid", "expand_esco": False, "k_rrf": 40, "candidate_k": 40, "min_semantic_score": 0.28},
        {"name": "hybrid_k60_c50_sem0.30", "mode": "hybrid", "expand_esco": False, "k_rrf": 60, "candidate_k": 50, "min_semantic_score": 0.30},
        {"name": "hybrid_esco_k60_c40_sem0.28", "mode": "hybrid", "expand_esco": True, "k_rrf": 60, "candidate_k": 40, "min_semantic_score": 0.28},
        {"name": "semantic_only_sem0.28", "mode": "semantic", "expand_esco": False, "k_rrf": 60, "candidate_k": 25, "min_semantic_score": 0.28},
    ]

    trials: list[dict[str, Any]] = []
    for cand in candidates:
        res = evaluate_retrieval_mode(
            retriever,
            dev_questions,
            mode=cand["mode"],
            expand_esco=cand["expand_esco"],
            candidate_k=cand["candidate_k"],
            k_rrf=cand["k_rrf"],
            min_semantic_score=cand["min_semantic_score"],
        )
        mrr = res["chunk_level"]["mrr"]
        r5 = res["chunk_level"]["r@5"]
        abs_acc = res["abstention"]["correct_rate"]
        # Composite dev criterion balancing MRR, Recall@5, and abstention accuracy
        score = round(0.45 * mrr + 0.35 * r5 + 0.20 * abs_acc, 4)
        trials.append(
            {
                "name": cand["name"],
                "params": cand,
                "chunk_mrr": mrr,
                "chunk_r@5": r5,
                "doc_mrr": res["document_level"]["mrr"],
                "abstention_correct_rate": abs_acc,
                "mean_latency_ms": res["latency_ms"]["mean"],
                "composite_dev_score": score,
            }
        )

    trials.sort(key=lambda t: (-t["composite_dev_score"], -t["chunk_mrr"], t["mean_latency_ms"]))
    best = trials[0]
    baseline = next(t for t in trials if t["name"].startswith("baseline_"))
    return {
        "dev_question_count": len(dev_questions),
        "baseline": baseline,
        "selected": best,
        "retained_baseline": best["name"] == baseline["name"],
        "trials": trials,
    }


def run_ablation_study(
    retriever: HybridRetriever,
    heldout_questions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate retrieval & personalization ablations on the held-out split."""
    ret_comp = compare_retrieval_configs(retriever, heldout_questions)
    ablations = {}
    for name in ("semantic", "bm25", "hybrid", "hybrid_esco"):
        r = ret_comp["configs"][name]
        ablations[name] = {
            "chunk_mrr": r["chunk_level"]["mrr"],
            "chunk_r@5": r["chunk_level"]["r@5"],
            "chunk_ndcg@5": r["chunk_level"]["ndcg@5"],
            "doc_mrr": r["document_level"]["mrr"],
            "abstention_correct_rate": r["abstention"]["correct_rate"],
            "mean_latency_ms": r["latency_ms"]["mean"],
        }
    return {
        "retrieval_ablations": ablations,
        "paired_bootstrap_ci": ret_comp["paired_bootstrap_ci"],
    }


def run_evaluation_suite(
    *,
    mode: str = "smoke",
    eval_dir: Path | str = DEFAULT_EVAL_DIR,
    rebuild_benchmark: bool = False,
    gen_sample_limit: int = 15,
) -> dict[str, Any]:
    """Run requested evaluation mode ('smoke', 'retrieval', 'generation', 'full')."""
    out_dir = Path(eval_dir)
    results_dir = out_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    if rebuild_benchmark or not (out_dir / "benchmark_manifest.json").is_file():
        manifest = build_evaluation_benchmark(eval_dir=out_dir)
    else:
        manifest = json.loads((out_dir / "benchmark_manifest.json").read_text(encoding="utf-8"))

    dev_qs = load_benchmark_questions(out_dir, split="dev")
    heldout_qs = load_benchmark_questions(out_dir, split="heldout")
    all_qs = load_benchmark_questions(out_dir, split=None)

    retriever = create_hybrid_retriever()
    llm_client = OllamaClient()

    if mode == "smoke":
        smoke_qs = heldout_qs[:10]
        ret_res = compare_retrieval_configs(retriever, smoke_qs)
        perf_res = run_performance_benchmark(retriever, [q["question"] for q in smoke_qs[:5]])
        payload = {"mode": "smoke", "manifest": manifest, "retrieval": ret_res, "performance": perf_res}
        (results_dir / "smoke_results.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return payload

    # Retrieval evaluation on full held-out split (105 questions)
    heldout_retrieval = compare_retrieval_configs(retriever, heldout_qs)
    # Strip raw lists before saving compact JSON
    heldout_retrieval_save = {
        **heldout_retrieval,
        "configs": {
            k: {kk: vv for kk, vv in v.items() if not kk.startswith("raw_")}
            for k, v in heldout_retrieval["configs"].items()
        },
    }
    (results_dir / "retrieval_heldout_results.json").write_text(
        json.dumps(heldout_retrieval_save, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    dev_opt = run_dev_optimization(retriever, dev_qs)
    (results_dir / "dev_optimization_results.json").write_text(
        json.dumps(dev_opt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    ablation_res = run_ablation_study(retriever, heldout_qs)
    (results_dir / "ablation_results.json").write_text(
        json.dumps(ablation_res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    if mode == "retrieval":
        return {
            "mode": "retrieval",
            "manifest": manifest,
            "retrieval_heldout": heldout_retrieval_save,
            "dev_optimization": dev_opt,
            "ablation": ablation_res,
        }

    # Stratified held-out subset for CPU Llama 3.2 3B generation comparison (Configs A-E)
    # Select 2 questions per technical domain + 3 safety = 15 questions (75 cached LLM calls)
    stratified_gen_qs: list[dict[str, Any]] = []
    for dom in (
        "software_development",
        "ai_ml",
        "data_science_analytics",
        "cloud_devops",
        "cybersecurity",
        "qa_testing",
        "safety_unsupported",
    ):
        dom_h = [q for q in heldout_qs if q["domain"] == dom]
        take = 3 if dom == "safety_unsupported" else 2
        stratified_gen_qs.extend(dom_h[:take])
    stratified_gen_qs = stratified_gen_qs[:gen_sample_limit]

    gen_res = evaluate_generation_configs(
        retriever,
        llm_client,
        stratified_gen_qs,
        cache_path=results_dir / "gen_cache.jsonl",
        top_k=4,
    )
    (results_dir / "generation_results.json").write_text(
        json.dumps(gen_res["summary"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    if mode == "generation":
        return {"mode": "generation", "generation_summary": gen_res["summary"]}

    # Personalization, Safety, and Performance benchmarks
    pers_qs = [q for q in all_qs if q["domain"] == "personalized_assessment"]
    safe_qs = [q for q in all_qs if q["domain"] == "safety_unsupported"]

    assistant = PersonalizedCareerAssistant(retriever=retriever, llm_client=llm_client)
    pers_res = evaluate_personalization(assistant, pers_qs)
    (results_dir / "personalization_results.json").write_text(
        json.dumps(pers_res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    safety_res = evaluate_safety_and_reliability(
        retriever, llm_client, safe_qs, index_dir=DEFAULT_INDEX_DIR
    )
    (results_dir / "safety_results.json").write_text(
        json.dumps(safety_res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    perf_res = run_performance_benchmark(
        retriever, [q["question"] for q in heldout_qs[:25]], index_dir=DEFAULT_INDEX_DIR
    )
    (results_dir / "performance_results.json").write_text(
        json.dumps(perf_res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return {
        "mode": "full",
        "manifest": manifest,
        "retrieval_heldout": heldout_retrieval_save,
        "dev_optimization": dev_opt,
        "ablation": ablation_res,
        "generation_summary": gen_res["summary"],
        "personalization": pers_res,
        "safety": safety_res,
        "performance": perf_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Road2Hire Phase 16 RAG Evaluation Runner")
    parser.add_argument(
        "--mode",
        choices=("smoke", "retrieval", "generation", "full"),
        default="smoke",
    )
    parser.add_argument("--rebuild-benchmark", action="store_true")
    parser.add_argument("--gen-sample-limit", type=int, default=15)
    args = parser.parse_args()
    out = run_evaluation_suite(
        mode=args.mode,
        rebuild_benchmark=args.rebuild_benchmark,
        gen_sample_limit=args.gen_sample_limit,
    )
    print(json.dumps({"mode": out["mode"], "status": "completed"}, indent=2))


if __name__ == "__main__":
    main()
