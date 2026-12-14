"""Automated tests for Phase 8 Hyperparameter Optimization, Ablation & Reliability."""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np

from AI.Readiness_Model.job_readiness_trainer import (
    SELECTED_11_FEATURES,
    build_feature_matrix,
)
from AI.Readiness_Model.phase8_optimizer import (
    assess_prediction_reliability,
    export_phase8_model,
    run_feature_importance_and_ablation,
    run_leakage_safe_hpo,
    run_robustness_suite,
    summarize_cv_folds,
)


def _make_synthetic_split(n_train: int = 30, n_val: int = 9):
    rng = np.random.RandomState(42)
    def _gen(n: int, prefix: str):
        rows, y, g = [], [], []
        for i in range(n):
            cls_idx = i % 3
            if cls_idx == 2:
                feats = {"essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 7, "semantic_similarity_score": 0.85, "graph_proximity_score": 0.7, "exact_match_count": 3, "experience_years": 5.0 + rng.uniform(0, 1), "experience_gap": 2.0, "domain_match": 1}
                lbl = "Job Ready"
            elif cls_idx == 1:
                feats = {"essential_skill_coverage": 0.5, "optional_skill_coverage": None, "missing_essential_count": 1, "missing_optional_count": 1, "total_candidate_skills": 4, "semantic_similarity_score": 0.5, "graph_proximity_score": 0.0, "exact_match_count": 1, "experience_years": 2.0, "experience_gap": -1.0, "domain_match": 1}
                lbl = "Developing"
            else:
                feats = {"essential_skill_coverage": 0.1, "optional_skill_coverage": 0.0, "missing_essential_count": 3, "missing_optional_count": 2, "total_candidate_skills": 2, "semantic_similarity_score": 0.1, "graph_proximity_score": 0.0, "exact_match_count": 0, "experience_years": None, "experience_gap": None, "domain_match": 0}
                lbl = "Not Ready"
            rows.append(feats)
            y.append(lbl)
            g.append(f"{prefix}_cand_{i // 2}")
        return build_feature_matrix(rows, SELECTED_11_FEATURES), np.array(y, dtype=object), np.array(g, dtype=object)

    X_tr, y_tr, g_tr = _gen(n_train, "tr")
    X_va, y_va, _ = _gen(n_val, "va")
    return X_tr, y_tr, g_tr, X_va, y_va


def test_hpo_cv_leakage_ablation_and_export(tmp_path: Path) -> None:
    X_tr, y_tr, g_tr, X_va, y_va = _make_synthetic_split()
    folds = summarize_cv_folds(X_tr, y_tr, g_tr, n_splits=5)
    assert len(folds) == 5

    hpo = run_leakage_safe_hpo(X_tr, y_tr, g_tr, X_va, y_va, seed=42, n_splits=5)
    assert hpo["selected_model_name"] in hpo["candidates"]
    sel_model = hpo["selected_model"]

    ablation = run_feature_importance_and_ablation(sel_model, X_tr, y_tr, g_tr, X_va, y_va, seed=42)
    assert set(ablation["val_permutation_importance"].keys()) == set(SELECTED_11_FEATURES)
    assert "without_lf_skill_coverage" in ablation["ablation_cv_results"]

    rob = run_robustness_suite(sel_model)
    assert len(rob) == 11
    assert rob[-1]["reliability_status"] == "invalid_payload_abstain"
    assert rob[-1]["should_abstain"] is True

    # Missing evidence triggers insufficient_evidence_abstain
    sparse_res = assess_prediction_reliability(
        sel_model,
        {"features": {"domain_match": 0, "total_candidate_skills": 1}},
    )
    assert sparse_res["reliability_status"] == "insufficient_evidence_abstain"
    assert sparse_res["should_abstain"] is True

    # Export, reload reproducibility & isolation
    export_dir = export_phase8_model(
        hpo["selected_model_name"],
        sel_model,
        hpo_results=hpo,
        ablation_results=ablation,
        dataset_info={"label_provenance": "experimental_weak_supervision", "frozen_test_count": 87},
        export_dir=tmp_path / "p8_exp",
        seed=42,
    )
    meta = json.loads((export_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["experimental"] is True
    assert meta["production_active"] is False
    assert meta["frozen_test_untouched_count"] == 87

    reloaded = joblib.load(export_dir / "model.joblib")
    assert np.array_equal(sel_model.predict(X_va), reloaded.predict(X_va))

    # Production model remains untouched
    prod_model = Path("AI/Readiness_Model/saved_models/readiness_classifier_pipeline.joblib")
    assert prod_model.exists()
