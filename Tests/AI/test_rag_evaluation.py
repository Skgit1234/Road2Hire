"""Automated regression tests for Phase 16 RAG Evaluation & Optimization."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from AI.RAG.evaluation import (
    bootstrap_ci,
    build_evaluation_benchmark,
    detect_near_duplicates,
    evaluate_generation_configs,
    evaluate_roadmap_structure,
    hit_rate_at_k,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from AI.RAG.hybrid_retriever import HybridRetriever
from AI.RAG.llm_client import OllamaClient


def test_ir_metrics_on_known_toy_examples_and_empty_relevance() -> None:
    retrieved = ["c1", "c2", "c3", "c4", "c5"]
    rel = {"c2", "c5"}

    assert precision_at_k(retrieved, rel, 1) == 0.0
    assert precision_at_k(retrieved, rel, 2) == 0.5
    assert recall_at_k(retrieved, rel, 2) == 0.5
    assert recall_at_k(retrieved, rel, 5) == 1.0
    assert hit_rate_at_k(retrieved, rel, 1) == 0.0
    assert hit_rate_at_k(retrieved, rel, 2) == 1.0
    assert reciprocal_rank(retrieved, rel) == 0.5
    assert 0.0 < (ndcg_at_k(retrieved, rel, 5) or 0.0) < 1.0

    # Empty relevance set must return None rather than dividing by zero
    assert recall_at_k(retrieved, set(), 5) is None
    assert hit_rate_at_k(retrieved, set(), 5) is None
    assert reciprocal_rank(retrieved, set()) is None
    assert ndcg_at_k(retrieved, set(), 5) is None

    ci = bootstrap_ci([0.8, 0.9, 1.0, 0.7], [0.5, 0.6, 0.7, 0.4], n_resamples=200)
    assert ci["mean"] > 0.0
    assert ci["ci_low"] <= ci["mean"] <= ci["ci_high"]


def test_duplicate_detection_and_deterministic_benchmark_splits(tmp_path: Path) -> None:
    qs = [
        {"question_id": "q1", "question": "How should I learn Python as a beginner?"},
        {"question_id": "q2", "question": "How should I learn Python as a beginner"},
        {"question_id": "q3", "question": "What are Kubernetes Pods and Deployments?"},
    ]
    dups = detect_near_duplicates(qs, threshold=0.85)
    assert len(dups) == 1
    assert dups[0][:2] == ("q1", "q2")

    # Build minimal temp KB & verify deterministic benchmark split + manifest checksums
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    chunks_path = kb_dir / "chunks.jsonl"
    sample_chunk = {
        "chunk_id": "d1::chunk_0000",
        "doc_id": "d1",
        "title": "Python for Beginners",
        "text": "Learn Python data structures, Docker, Kubernetes, Pandas, Pytest, OWASP.",
        "domain": "software_development",
        "source_type": "official_documentation",
        "skills": ["Python"],
    }
    chunks_path.write_text(json.dumps(sample_chunk) + "\n", encoding="utf-8")
    import hashlib

    sha = hashlib.sha256(chunks_path.read_bytes()).hexdigest()
    (kb_dir / "metadata.json").write_text(
        json.dumps({"kb_version": "1.1.0", "files": {"chunks.jsonl": {"sha256": sha}}}),
        encoding="utf-8",
    )

    m1 = build_evaluation_benchmark(kb_dir=kb_dir, eval_dir=tmp_path / "eval1")
    m2 = build_evaluation_benchmark(kb_dir=kb_dir, eval_dir=tmp_path / "eval2")
    assert m1["total_questions"] == 150
    assert m1["heldout_frozen_sha256"] == m2["heldout_frozen_sha256"]
    assert m1["split_counts"]["dev"] + m1["split_counts"]["heldout"] == 150


def test_roadmap_validation_and_generation_cache_resumption(tmp_path: Path) -> None:
    good_rm = {
        "target_role": "DevOps Engineer",
        "estimated_duration": "4 weeks",
        "study_time_assumptions": "2 hours daily",
        "ordered_stages": [
            {"stage_number": 1, "skills_covered": ["Docker"], "milestones": ["Done"]},
        ],
        "capstone_project": {"title": "Capstone"},
        "advisory_disclaimer": "Advisory only.",
    }
    assert evaluate_roadmap_structure(good_rm)["valid"] is True
    assert evaluate_roadmap_structure({"target_role": "DevOps"})["valid"] is False

    # Generation cache resumption avoids duplicate LLM calls on rerun
    cache_path = tmp_path / "gen_cache.jsonl"
    client = OllamaClient()
    retriever = HybridRetriever(vector_store=None, keyword_retriever=None)
    qs = [
        {
            "question_id": "q_t1",
            "question": "How should I learn Python?",
            "domain": "software_development",
            "expected_key_facts": ["Python"],
            "expected_abstention": False,
        }
    ]
    with patch.object(
        client,
        "generate",
        return_value={
            "status": "success",
            "text": "Start with Python basics.",
            "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            "timings": {"wall_latency_ms": 20.0, "tokens_per_second": 15.0},
        },
    ) as mock_gen:
        r1 = evaluate_generation_configs(
            retriever, client, qs, cache_path=cache_path, configs=("A_no_retrieval",)
        )
        assert mock_gen.call_count == 1
        assert r1["summary"]["A_no_retrieval"]["mean_key_fact_recall"] == 1.0

        # Second call loads from cache without invoking Ollama again
        r2 = evaluate_generation_configs(
            retriever, client, qs, cache_path=cache_path, configs=("A_no_retrieval",)
        )
        assert mock_gen.call_count == 1
        assert r2["summary"]["A_no_retrieval"]["evaluated_count"] == 1
