"""Road2Hire Phase 16 RAG Evaluation & Optimization package."""

from AI.RAG.evaluation.benchmark_builder import (
    DEFAULT_EVAL_DIR,
    DOMAIN_TARGETS,
    build_evaluation_benchmark,
    detect_near_duplicates,
    load_benchmark_questions,
)
from AI.RAG.evaluation.evaluation_runner import (
    run_ablation_study,
    run_dev_optimization,
    run_evaluation_suite,
)
from AI.RAG.evaluation.generation_evaluator import (
    GENERATION_CONFIGS,
    evaluate_generation_configs,
)
from AI.RAG.evaluation.performance_benchmark import run_performance_benchmark
from AI.RAG.evaluation.personalization_evaluator import (
    evaluate_personalization,
    evaluate_roadmap_structure,
)
from AI.RAG.evaluation.retrieval_evaluator import (
    bootstrap_ci,
    compare_retrieval_configs,
    evaluate_retrieval_mode,
    hit_rate_at_k,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from AI.RAG.evaluation.safety_evaluator import evaluate_safety_and_reliability

__all__ = [
    "DEFAULT_EVAL_DIR",
    "DOMAIN_TARGETS",
    "GENERATION_CONFIGS",
    "bootstrap_ci",
    "build_evaluation_benchmark",
    "compare_retrieval_configs",
    "detect_near_duplicates",
    "evaluate_generation_configs",
    "evaluate_personalization",
    "evaluate_retrieval_mode",
    "evaluate_roadmap_structure",
    "evaluate_safety_and_reliability",
    "hit_rate_at_k",
    "load_benchmark_questions",
    "ndcg_at_k",
    "precision_at_k",
    "recall_at_k",
    "reciprocal_rank",
    "run_ablation_study",
    "run_dev_optimization",
    "run_evaluation_suite",
    "run_performance_benchmark",
]
