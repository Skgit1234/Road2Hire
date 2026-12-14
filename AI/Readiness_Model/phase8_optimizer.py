"""Phase 8: Leakage-Safe Hyperparameter Optimization, Ablation & Prediction Reliability."""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GridSearchCV, RandomizedSearchCV, StratifiedGroupKFold, cross_validate
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from AI.Readiness_Model.job_readiness_trainer import (
    DEFAULT_V2_FINAL_ROOT,
    SELECTED_11_FEATURES,
    _evaluate_predictions,
    build_feature_matrix,
    load_v2_train_val_datasets,
)
from AI.Readiness_Model.weak_supervision import READINESS_CLASSES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PHASE8_EXPORT_DIR = (
    PROJECT_ROOT / "AI" / "Readiness_Model" / "saved_models" / "v2_phase8_experimental"
)


def summarize_cv_folds(
    X_train: np.ndarray,
    y_train: np.ndarray,
    groups: np.ndarray,
    *,
    n_splits: int = 5,
) -> list[dict[str, Any]]:
    """Return fold sizes, unique candidates, and class distributions for StratifiedGroupKFold."""
    cv = StratifiedGroupKFold(n_splits=n_splits)
    folds: list[dict[str, Any]] = []
    for fold_idx, (tr_idx, va_idx) in enumerate(cv.split(X_train, y_train, groups)):
        tr_cands = set(groups[tr_idx])
        va_cands = set(groups[va_idx])
        assert not (tr_cands & va_cands), f"Candidate overlap in fold {fold_idx}"
        folds.append(
            {
                "fold": fold_idx,
                "train_size": int(len(tr_idx)),
                "val_size": int(len(va_idx)),
                "val_unique_candidates": int(len(va_cands)),
                "val_class_dist": dict(Counter(y_train[va_idx])),
            }
        )
    return folds


def run_leakage_safe_hpo(
    X_train: np.ndarray,
    y_train: np.ndarray,
    groups: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    *,
    seed: int = 42,
    n_splits: int = 5,
) -> dict[str, Any]:
    """Run group-aware CV HPO on train only, comparing against Phase 7 baseline RF."""
    cv = StratifiedGroupKFold(n_splits=n_splits)
    fold_summary = summarize_cv_folds(X_train, y_train, groups, n_splits=n_splits)

    # Phase 7 Baseline Random Forest (reproduced with 5-fold CV)
    baseline_rf = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
            (
                "clf",
                RandomForestClassifier(
                    n_estimators=150,
                    max_depth=6,
                    min_samples_leaf=3,
                    class_weight="balanced",
                    random_state=seed,
                ),
            ),
        ]
    )
    t0 = time.perf_counter()
    base_cv = cross_validate(
        baseline_rf,
        X_train,
        y_train,
        groups=groups,
        cv=cv,
        scoring={"macro_f1": "f1_macro", "bal_acc": "balanced_accuracy"},
    )
    baseline_rf.fit(X_train, y_train)
    base_time = round(time.perf_counter() - t0, 4)

    # Search spaces
    lr_pipe = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(solver="lbfgs", max_iter=1500, random_state=seed)),
        ]
    )
    lr_grid = GridSearchCV(
        lr_pipe,
        param_grid={
            "clf__C": [0.1, 0.5, 1.0, 5.0, 10.0],
            "clf__class_weight": ["balanced", None],
        },
        cv=cv,
        scoring="f1_macro",
        refit=True,
    )

    rf_pipe = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
            ("clf", RandomForestClassifier(random_state=seed)),
        ]
    )
    rf_search = RandomizedSearchCV(
        rf_pipe,
        param_distributions={
            "clf__n_estimators": [100, 150, 250],
            "clf__max_depth": [4, 6, 8, None],
            "clf__min_samples_split": [2, 5],
            "clf__min_samples_leaf": [1, 3, 5],
            "clf__max_features": ["sqrt", 0.7],
            "clf__class_weight": ["balanced", "balanced_subsample"],
        },
        n_iter=24,
        cv=cv,
        scoring="f1_macro",
        random_state=seed,
        refit=True,
    )

    hgb_pipe = Pipeline(
        [("clf", HistGradientBoostingClassifier(class_weight="balanced", random_state=seed))]
    )
    hgb_search = RandomizedSearchCV(
        hgb_pipe,
        param_distributions={
            "clf__learning_rate": [0.03, 0.05, 0.1],
            "clf__max_iter": [80, 120, 200],
            "clf__max_leaf_nodes": [7, 15, 31],
            "clf__min_samples_leaf": [3, 5, 10],
            "clf__l2_regularization": [0.1, 1.0, 5.0],
        },
        n_iter=24,
        cv=cv,
        scoring="f1_macro",
        random_state=seed,
        refit=True,
    )

    candidates: dict[str, dict[str, Any]] = {}
    fitted_estimators: dict[str, Pipeline] = {"phase7_baseline_rf": baseline_rf}

    # Evaluate baseline RF
    t_inf0 = time.perf_counter()
    va_pred_base = baseline_rf.predict(X_val)
    inf_ms_base = round((time.perf_counter() - t_inf0) * 1000.0, 4)
    tr_m_base = _evaluate_predictions(y_train, baseline_rf.predict(X_train))
    va_m_base = _evaluate_predictions(y_val, va_pred_base)
    candidates["phase7_baseline_rf"] = {
        "best_params": {"n_estimators": 150, "max_depth": 6, "min_samples_leaf": 3, "class_weight": "balanced"},
        "cv_macro_f1_mean": round(float(np.mean(base_cv["test_macro_f1"])), 4),
        "cv_macro_f1_std": round(float(np.std(base_cv["test_macro_f1"])), 4),
        "cv_bal_acc_mean": round(float(np.mean(base_cv["test_bal_acc"])), 4),
        "train": tr_m_base,
        "val": va_m_base,
        "overfitting_macro_f1_gap": round(tr_m_base["macro_f1"] - va_m_base["macro_f1"], 4),
        "search_time_sec": base_time,
        "val_inference_ms": inf_ms_base,
    }

    for name, search in (
        ("tuned_logistic_regression", lr_grid),
        ("tuned_random_forest", rf_search),
        ("tuned_hist_gradient_boosting", hgb_search),
    ):
        ts = time.perf_counter()
        search.fit(X_train, y_train, groups=groups)
        search_sec = round(time.perf_counter() - ts, 4)
        best_est: Pipeline = search.best_estimator_
        fitted_estimators[name] = best_est

        best_idx = int(search.best_index_)
        cv_mean = float(search.cv_results_["mean_test_score"][best_idx])
        cv_std = float(search.cv_results_["std_test_score"][best_idx])

        t_inf = time.perf_counter()
        va_pred = best_est.predict(X_val)
        inf_ms = round((time.perf_counter() - t_inf) * 1000.0, 4)
        tr_m = _evaluate_predictions(y_train, best_est.predict(X_train))
        va_m = _evaluate_predictions(y_val, va_pred)

        candidates[name] = {
            "best_params": {k.replace("clf__", ""): v for k, v in search.best_params_.items()},
            "cv_macro_f1_mean": round(cv_mean, 4),
            "cv_macro_f1_std": round(cv_std, 4),
            "cv_bal_acc_mean": None,
            "train": tr_m,
            "val": va_m,
            "overfitting_macro_f1_gap": round(tr_m["macro_f1"] - va_m["macro_f1"], 4),
            "search_time_sec": search_sec,
            "val_inference_ms": inf_ms,
        }

    # Select best model by CV Macro F1 + Val Macro F1 + generalization stability
    # Retain Phase 7 baseline RF if tuned models do not meaningfully outperform on CV & val
    best_name = max(
        candidates.keys(),
        key=lambda m: (
            round(candidates[m]["cv_macro_f1_mean"], 3),
            round(candidates[m]["val"]["macro_f1"], 3),
            -abs(candidates[m]["overfitting_macro_f1_gap"]),
            1 if m == "phase7_baseline_rf" else 0,
        ),
    )

    return {
        "cv_strategy": f"StratifiedGroupKFold(n_splits={n_splits}, group=candidate_id)",
        "fold_summary": fold_summary,
        "candidates": candidates,
        "fitted_estimators": fitted_estimators,
        "selected_model_name": best_name,
        "selected_model": fitted_estimators[best_name],
    }


def run_feature_importance_and_ablation(
    model: Pipeline,
    X_train: np.ndarray,
    y_train: np.ndarray,
    groups: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute permutation importance, RF Gini importance, and CV ablation experiments."""
    perm = permutation_importance(
        model, X_val, y_val, scoring="f1_macro", n_repeats=15, random_state=seed
    )
    perm_scores = {
        name: {
            "mean": round(float(perm.importances_mean[i]), 4),
            "std": round(float(perm.importances_std[i]), 4),
        }
        for i, name in enumerate(feature_names)
    }

    rf_imp: dict[str, float] = {}
    clf = model.named_steps.get("clf")
    if hasattr(clf, "feature_importances_"):
        raw_imp = clf.feature_importances_
        for i, name in enumerate(feature_names):
            rf_imp[name] = round(float(raw_imp[i]), 4)

    # Ablation subsets evaluated with 5-fold StratifiedGroupKFold on train
    cv = StratifiedGroupKFold(n_splits=5)
    ablation_subsets: dict[str, list[str]] = {
        "all_11_features": list(feature_names),
        "without_lf_skill_coverage": [
            f for f in feature_names if f not in ("essential_skill_coverage", "optional_skill_coverage")
        ],
        "without_experience_gap": [f for f in feature_names if f != "experience_gap"],
        "without_domain_match": [f for f in feature_names if f != "domain_match"],
        "dense_zero_missing_only": [
            "missing_essential_count",
            "missing_optional_count",
            "total_candidate_skills",
            "semantic_similarity_score",
            "graph_proximity_score",
            "exact_match_count",
            "domain_match",
        ],
    }
    ablation_results: dict[str, dict[str, Any]] = {}
    for sub_name, cols in ablation_subsets.items():
        col_idx = [feature_names.index(c) for c in cols]
        X_sub = X_train[:, col_idx]
        pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
                (
                    "clf",
                    RandomForestClassifier(
                        n_estimators=150,
                        max_depth=6,
                        min_samples_leaf=3,
                        class_weight="balanced",
                        random_state=seed,
                    ),
                ),
            ]
        )
        scores = cross_validate(
            pipe, X_sub, y_train, groups=groups, cv=cv, scoring="f1_macro"
        )["test_score"]
        ablation_results[sub_name] = {
            "feature_count": len(cols),
            "cv_macro_f1_mean": round(float(np.mean(scores)), 4),
            "cv_macro_f1_std": round(float(np.std(scores)), 4),
        }

    return {
        "val_permutation_importance": perm_scores,
        "rf_impurity_importance": rf_imp,
        "ablation_cv_results": ablation_results,
    }


def assess_prediction_reliability(
    model: Pipeline,
    feature_payload: dict[str, Any],
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
    min_max_prob: float = 0.55,
    min_margin: float = 0.15,
    min_completeness: float = 0.55,
) -> dict[str, Any]:
    """Predict readiness with explicit evidence-completeness and abstention reliability."""
    feats = feature_payload.get("features") if isinstance(feature_payload, dict) else None
    if not isinstance(feats, dict) or not feats:
        return {
            "predicted_class": None,
            "class_probabilities": {},
            "confidence_margin": None,
            "evidence_completeness": 0.0,
            "reliability_status": "invalid_payload_abstain",
            "should_abstain": True,
            "experimental": True,
            "note": "Invalid or empty feature payload; abstaining from prediction.",
        }

    non_null = sum(1 for name in feature_names if feats.get(name) is not None)
    completeness = round(non_null / len(feature_names), 4)
    X = build_feature_matrix([feats], feature_names)
    pred = str(model.predict(X)[0])

    probs_dict: dict[str, float] = {}
    max_prob = 0.0
    margin = 0.0
    if hasattr(model, "predict_proba"):
        raw = model.predict_proba(X)[0]
        sorted_p = sorted((float(p) for p in raw), reverse=True)
        max_prob = sorted_p[0]
        margin = sorted_p[0] - (sorted_p[1] if len(sorted_p) > 1 else 0.0)
        probs_dict = {str(c): round(float(p), 4) for c, p in zip(model.classes_, raw)}

    reasons: list[str] = []
    if completeness < min_completeness:
        reasons.append(f"evidence_completeness={completeness:.2f} < {min_completeness}")
    if max_prob < min_max_prob:
        reasons.append(f"max_probability={max_prob:.2f} < {min_max_prob}")
    if margin < min_margin:
        reasons.append(f"confidence_margin={margin:.2f} < {min_margin}")

    should_abstain = len(reasons) > 0
    if completeness < min_completeness:
        status = "insufficient_evidence_abstain"
    elif should_abstain:
        status = "low_confidence_abstain"
    else:
        status = "reliable_experimental"

    return {
        "predicted_class": pred,
        "class_probabilities": probs_dict,
        "max_probability": round(max_prob, 4),
        "confidence_margin": round(margin, 4),
        "evidence_completeness": completeness,
        "reliability_status": status,
        "should_abstain": should_abstain,
        "abstention_reasons": reasons,
        "experimental": True,
        "probability_disclaimer": (
            "Estimated class scores are uncalibrated experimental model outputs over "
            "weak-supervision targets, not calibrated hiring probabilities."
        ),
    }


def run_robustness_suite(
    model: Pipeline,
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
) -> list[dict[str, Any]]:
    """Run behavioural checks on 11 synthetic edge-case candidate-JD scenarios."""
    scenarios: list[tuple[str, dict[str, Any]]] = [
        ("1. Strong Match", {"essential_skill_coverage": 1.0, "optional_skill_coverage": 1.0, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 8, "semantic_similarity_score": 0.9, "graph_proximity_score": 0.8, "exact_match_count": 5, "experience_years": 5.0, "experience_gap": 2.0, "domain_match": 1}),
        ("2. Partial Match", {"essential_skill_coverage": 0.5, "optional_skill_coverage": 0.5, "missing_essential_count": 2, "missing_optional_count": 1, "total_candidate_skills": 5, "semantic_similarity_score": 0.65, "graph_proximity_score": 0.7, "exact_match_count": 1, "experience_years": 2.5, "experience_gap": -0.5, "domain_match": 1}),
        ("3. Weak Match", {"essential_skill_coverage": 0.0, "optional_skill_coverage": 0.0, "missing_essential_count": 5, "missing_optional_count": 3, "total_candidate_skills": 2, "semantic_similarity_score": 0.1, "graph_proximity_score": 0.0, "exact_match_count": 0, "experience_years": 0.5, "experience_gap": -4.5, "domain_match": 0}),
        ("4. Missing Experience", {"essential_skill_coverage": 0.8, "optional_skill_coverage": 0.5, "missing_essential_count": 1, "missing_optional_count": 1, "total_candidate_skills": 6, "semantic_similarity_score": 0.7, "graph_proximity_score": 0.0, "exact_match_count": 2, "experience_years": None, "experience_gap": None, "domain_match": 1}),
        ("5. Missing Skill Coverage", {"essential_skill_coverage": None, "optional_skill_coverage": None, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 5, "semantic_similarity_score": 0.6, "graph_proximity_score": 0.7, "exact_match_count": 2, "experience_years": 4.0, "experience_gap": 1.0, "domain_match": 1}),
        ("6. No Preferred Skills", {"essential_skill_coverage": 1.0, "optional_skill_coverage": None, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 6, "semantic_similarity_score": 0.85, "graph_proximity_score": 0.0, "exact_match_count": 3, "experience_years": 4.0, "experience_gap": 1.0, "domain_match": 1}),
        ("7. Unseen Domain", {"essential_skill_coverage": 0.8, "optional_skill_coverage": 0.5, "missing_essential_count": 1, "missing_optional_count": 1, "total_candidate_skills": 6, "semantic_similarity_score": 0.7, "graph_proximity_score": 0.5, "exact_match_count": 2, "experience_years": 4.0, "experience_gap": 1.0, "domain_match": 0}),
        ("8. Incomplete Resume", {"essential_skill_coverage": None, "optional_skill_coverage": None, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 1, "semantic_similarity_score": 0.0, "graph_proximity_score": 0.0, "exact_match_count": 0, "experience_years": None, "experience_gap": None, "domain_match": 0}),
        ("9. Extreme High Exp", {"essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 12, "semantic_similarity_score": 0.8, "graph_proximity_score": 0.0, "exact_match_count": 4, "experience_years": 35.0, "experience_gap": 30.0, "domain_match": 1}),
        ("10. Conflicting Skill vs Exp", {"essential_skill_coverage": 1.0, "optional_skill_coverage": 1.0, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 7, "semantic_similarity_score": 0.9, "graph_proximity_score": 0.0, "exact_match_count": 4, "experience_years": 0.0, "experience_gap": -5.0, "domain_match": 1}),
        ("11. Invalid Empty Payload", {}),
    ]
    results: list[dict[str, Any]] = []
    for name, feats in scenarios:
        rel = assess_prediction_reliability(model, {"features": feats} if feats else {}, feature_names=feature_names)
        results.append({"scenario": name, **rel})
    return results


def export_phase8_model(
    model_name: str,
    model: Pipeline,
    *,
    hpo_results: dict[str, Any],
    ablation_results: dict[str, Any],
    dataset_info: dict[str, Any],
    export_dir: Path = DEFAULT_PHASE8_EXPORT_DIR,
    seed: int = 42,
) -> Path:
    """Export final Phase 8 experimental model artifacts, reliability config, and model card."""
    export_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, export_dir / "model.joblib")

    cand_metrics = hpo_results["candidates"][model_name]
    metadata = {
        "phase": "phase_8_optimized_experimental",
        "model_name": model_name,
        "experimental": True,
        "production_active": False,
        "label_provenance": dataset_info.get("label_provenance", "experimental_weak_supervision"),
        "feature_names": list(SELECTED_11_FEATURES),
        "classes": list(READINESS_CLASSES),
        "hyperparameters": cand_metrics["best_params"],
        "cv_strategy": hpo_results["cv_strategy"],
        "cv_macro_f1_mean": cand_metrics["cv_macro_f1_mean"],
        "cv_macro_f1_std": cand_metrics["cv_macro_f1_std"],
        "validation_metrics": cand_metrics["val"],
        "overfitting_macro_f1_gap": cand_metrics["overfitting_macro_f1_gap"],
        "ablation_summary": ablation_results["ablation_cv_results"],
        "reliability_config": {
            "min_max_prob": 0.55,
            "min_margin": 0.15,
            "min_completeness": 0.55,
            "calibrated": False,
        },
        "random_seed": seed,
        "frozen_test_untouched_count": dataset_info.get("frozen_test_count", 0),
        "dependency_versions": {
            "scikit_learn": sklearn.__version__,
            "joblib": joblib.__version__,
            "numpy": np.__version__,
        },
    }
    (export_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (export_dir / "MODEL_CARD.md").write_text(
        f"""# Road2Hire V2 Phase 8 Experimental Model Card

- **Selected Model:** `{model_name}` (`experimental: true`, `production_active: false`)
- **Label Provenance:** `{metadata['label_provenance']}`
- **CV Strategy:** `{metadata['cv_strategy']}`
- **5-Fold CV Macro F1:** `{metadata['cv_macro_f1_mean']} ± {metadata['cv_macro_f1_std']}`
- **Development Val Macro F1:** `{cand_metrics['val']['macro_f1']}` | **Balanced Accuracy:** `{cand_metrics['val']['balanced_accuracy']}`
- **Reliability Policy:** Uncalibrated probabilities; abstains when `evidence_completeness < 0.55`, `max_probability < 0.55`, or `confidence_margin < 0.15`.
- **Limitations:** Trained on experimental weak-supervision targets (`n=150`); frozen test (`n=87`) untouched until genuine human labels complete.
""",
        encoding="utf-8",
    )
    return export_dir


def run_phase8_pipeline(
    v2_final_root: Path = DEFAULT_V2_FINAL_ROOT,
    export_dir: Path = DEFAULT_PHASE8_EXPORT_DIR,
    seed: int = 42,
) -> dict[str, Any]:
    """Execute complete Phase 8 HPO, ablation, robustness, reliability, and export."""
    dataset = load_v2_train_val_datasets(v2_final_root)
    tr_rows = dataset["train_rows"]
    va_rows = dataset["val_rows"]

    X_train = build_feature_matrix(tr_rows, SELECTED_11_FEATURES)
    y_train = np.array([r["weak_readiness_label"] for r in tr_rows], dtype=object)
    groups = np.array([r["candidate_id"] for r in tr_rows], dtype=object)
    X_val = build_feature_matrix(va_rows, SELECTED_11_FEATURES)
    y_val = np.array([r["weak_readiness_label"] for r in va_rows], dtype=object)

    hpo = run_leakage_safe_hpo(X_train, y_train, groups, X_val, y_val, seed=seed, n_splits=5)
    sel_name = hpo["selected_model_name"]
    sel_model = hpo["selected_model"]

    ablation = run_feature_importance_and_ablation(
        sel_model, X_train, y_train, groups, X_val, y_val, seed=seed
    )
    robustness = run_robustness_suite(sel_model)
    out_dir = export_phase8_model(
        sel_name,
        sel_model,
        hpo_results=hpo,
        ablation_results=ablation,
        dataset_info=dataset,
        export_dir=export_dir,
        seed=seed,
    )
    reloaded = joblib.load(out_dir / "model.joblib")
    reload_ok = bool(np.array_equal(sel_model.predict(X_val), reloaded.predict(X_val)))

    return {
        "cv_strategy": hpo["cv_strategy"],
        "fold_summary": hpo["fold_summary"],
        "candidates": hpo["candidates"],
        "selected_model_name": sel_name,
        "ablation": ablation,
        "robustness_summary": [
            {
                "scenario": r["scenario"],
                "predicted_class": r["predicted_class"],
                "reliability_status": r["reliability_status"],
                "should_abstain": r["should_abstain"],
                "evidence_completeness": r["evidence_completeness"],
            }
            for r in robustness
        ],
        "export_dir": str(out_dir),
        "reload_consistency_ok": reload_ok,
    }


if __name__ == "__main__":
    print(json.dumps(run_phase8_pipeline(), indent=2))
