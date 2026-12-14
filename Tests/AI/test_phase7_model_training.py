"""Automated tests for Phase 7 Job-Specific Model Training, Export & Inference."""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pytest

from AI.Readiness_Model.job_readiness_trainer import (
    SELECTED_11_FEATURES,
    build_feature_matrix,
    export_experimental_model,
    load_v2_train_val_datasets,
    predict_job_readiness,
    run_phase7_training,
    train_and_compare_models,
)
from AI.Readiness_Model.weak_supervision import apply_weak_supervision


def _make_synthetic_v2_root(base: Path, *, inject_leakage: bool = False) -> Path:
    root = base / "V2_Final"
    (root / "features").mkdir(parents=True, exist_ok=True)
    (root / "splits").mkdir(parents=True, exist_ok=True)

    rows = []
    pair_splits = {}
    for i in range(30):
        pid = f"p_{i}"
        cid = "shared_c" if (inject_leakage and i in (0, 20)) else f"c_{i}"
        jid = f"j_{i}"
        if i % 3 == 0:
            feats = {"essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 6, "semantic_similarity_score": 0.85, "graph_proximity_score": 0.7, "exact_match_count": 3, "experience_years": 5.0, "experience_gap": 2.0, "domain_match": 1}
        elif i % 3 == 1:
            feats = {"essential_skill_coverage": 0.5, "optional_skill_coverage": None, "missing_essential_count": 1, "missing_optional_count": 1, "total_candidate_skills": 4, "semantic_similarity_score": 0.5, "graph_proximity_score": 0.0, "exact_match_count": 1, "experience_years": 2.0, "experience_gap": -1.0, "domain_match": 1}
        else:
            feats = {"essential_skill_coverage": 0.1, "optional_skill_coverage": 0.0, "missing_essential_count": 3, "missing_optional_count": 2, "total_candidate_skills": 2, "semantic_similarity_score": 0.1, "graph_proximity_score": 0.0, "exact_match_count": 0, "experience_years": None, "experience_gap": None, "domain_match": 0}
        rows.append({"pair_id": pid, "candidate_id": cid, "job_id": jid, "features": feats})
        pair_splits[pid] = "train" if i < 18 else ("val" if i < 24 else "test")

    (root / "features" / "readiness_578_features.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    (root / "splits" / "frozen_readiness_578_splits.json").write_text(
        json.dumps(
            {
                "pair_splits": pair_splits,
                "excluded_cross_partition_count": 0,
                "leakage_checks": {"candidate_overlap": 0, "job_overlap": 0, "content_hash_overlap": 0, "passed": True},
            }
        ),
        encoding="utf-8",
    )
    return root


def test_weak_supervision_abstention_ties_and_provenance() -> None:
    rows = [
        {"pair_id": "strong", "features": {"essential_skill_coverage": 0.9, "experience_gap": 1.0, "domain_match": 1, "missing_essential_count": 0, "exact_match_count": 3}},
        # Tie: skill=Job Ready (0.8), experience=Not Ready (-3.0), domain_and_gaps=None -> abstains
        {"pair_id": "tie", "features": {"essential_skill_coverage": 0.8, "experience_gap": -3.0, "domain_match": 0, "missing_essential_count": 1, "exact_match_count": 1}},
        # No LF fires
        {"pair_id": "empty", "features": {"essential_skill_coverage": None, "overall_skill_compatibility": None, "experience_gap": None, "experience_years": None, "domain_match": 0, "missing_essential_count": 0, "exact_match_count": 1, "semantic_similarity_score": 0.5}},
    ]
    ws = apply_weak_supervision(rows)
    assert ws["label_provenance"] == "experimental_weak_supervision"
    assert ws["labelled_count"] == 1
    assert ws["abstained_count"] == 2
    assert ws["labelled_rows"][0]["weak_readiness_label"] == "Job Ready"
    assert "heuristic rules" in ws["circularity_warning"].lower()


def test_missing_values_preserved_as_nan_and_feature_ordering() -> None:
    rows = [{"features": {"essential_skill_coverage": None, "domain_match": 1}}]
    X = build_feature_matrix(rows, SELECTED_11_FEATURES)
    assert X.shape == (1, len(SELECTED_11_FEATURES))
    assert np.isnan(X[0, 0])
    assert X[0, SELECTED_11_FEATURES.index("domain_match")] == 1.0


def test_eligibility_and_leakage_guards(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_v2_train_val_datasets(tmp_path / "nonexistent")

    leaked_root = _make_synthetic_v2_root(tmp_path, inject_leakage=True)
    with pytest.raises(RuntimeError, match="overlap"):
        load_v2_train_val_datasets(leaked_root)


def test_end_to_end_training_export_reload_and_inference(tmp_path: Path) -> None:
    v2_root = _make_synthetic_v2_root(tmp_path)
    export_dir = tmp_path / "saved_model"
    summary = run_phase7_training(v2_final_root=v2_root, export_dir=export_dir, seed=42)

    assert summary["reload_consistency_ok"] is True
    assert summary["dataset"]["frozen_test_count"] == 6
    assert summary["selected_model_name"] in {"logistic_regression", "random_forest", "hist_gradient_boosting"}
    assert (export_dir / "model.joblib").exists()
    assert (export_dir / "metadata.json").exists()
    assert (export_dir / "MODEL_CARD.md").exists()

    meta = json.loads((export_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["experimental"] is True
    assert meta["production_active"] is False
    assert tuple(meta["feature_names"]) == SELECTED_11_FEATURES

    pred = predict_job_readiness(
        {"features": {"essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 6, "semantic_similarity_score": 0.85, "graph_proximity_score": 0.7, "exact_match_count": 3, "experience_years": 5.0, "experience_gap": 2.0, "domain_match": 1}},
        model_dir=export_dir,
    )
    assert pred["predicted_class"] in {"Not Ready", "Developing", "Job Ready"}
    assert pred["experimental"] is True

    # Backward compatibility: existing occupation-based pipeline untouched
    from AI.Pipeline import Road2HirePipeline
    assert hasattr(Road2HirePipeline, "run")
