"""Phase 7 Job-Specific Readiness Model Training, Evaluation, Export & Inference."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from AI.Readiness_Model.weak_supervision import (
    READINESS_CLASSES,
    apply_weak_supervision,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_V2_FINAL_ROOT = PROJECT_ROOT / "Datasets" / "Processed" / "V2_Final"
DEFAULT_EXPORT_DIR = (
    PROJECT_ROOT / "AI" / "Readiness_Model" / "saved_models" / "v2_experimental_weak_supervision"
)

SELECTED_11_FEATURES: tuple[str, ...] = (
    "essential_skill_coverage",
    "optional_skill_coverage",
    "missing_essential_count",
    "missing_optional_count",
    "total_candidate_skills",
    "semantic_similarity_score",
    "graph_proximity_score",
    "exact_match_count",
    "experience_years",
    "experience_gap",
    "domain_match",
)


def build_feature_matrix(
    rows: list[dict[str, Any]],
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
) -> np.ndarray:
    """Convert feature dicts to float64 matrix preserving None as np.nan."""
    matrix = np.full((len(rows), len(feature_names)), np.nan, dtype=np.float64)
    for i, row in enumerate(rows):
        feats = row.get("features") or row
        for j, name in enumerate(feature_names):
            val = feats.get(name)
            if val is not None:
                matrix[i, j] = float(val)
    return matrix


def load_v2_train_val_datasets(
    v2_final_root: Path = DEFAULT_V2_FINAL_ROOT,
) -> dict[str, Any]:
    """Load 578-pair features and frozen 2D splits, isolating train/val from test."""
    feat_path = v2_final_root / "features" / "readiness_578_features.jsonl"
    split_path = v2_final_root / "splits" / "frozen_readiness_578_splits.json"
    if not feat_path.exists() or not split_path.exists():
        raise FileNotFoundError(
            f"Missing V2_Final artifacts: {feat_path} or {split_path}"
        )

    all_rows = [
        json.loads(line)
        for line in feat_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    splits = json.loads(split_path.read_text(encoding="utf-8"))
    if not splits.get("leakage_checks", {}).get("passed", False):
        raise RuntimeError(f"Frozen splits failed leakage check: {splits.get('leakage_checks')}")

    pair_splits = splits["pair_splits"]
    train_raw = [r for r in all_rows if pair_splits.get(r["pair_id"]) == "train"]
    val_raw = [r for r in all_rows if pair_splits.get(r["pair_id"]) == "val"]
    test_count = sum(1 for r in all_rows if pair_splits.get(r["pair_id"]) == "test")

    # Verify strict 0 overlap between train and val
    train_c = {r["candidate_id"] for r in train_raw}
    val_c = {r["candidate_id"] for r in val_raw}
    train_j = {r["job_id"] for r in train_raw}
    val_j = {r["job_id"] for r in val_raw}
    if (train_c & val_c) or (train_j & val_j):
        raise RuntimeError("Candidate or job overlap detected between train and val.")

    ws_train = apply_weak_supervision(train_raw)
    ws_val = apply_weak_supervision(val_raw)

    return {
        "total_records": len(all_rows),
        "train_raw_count": len(train_raw),
        "val_raw_count": len(val_raw),
        "frozen_test_count": test_count,
        "excluded_count": int(splits.get("excluded_cross_partition_count", 0)),
        "leakage_checks": splits["leakage_checks"],
        "train_ws": ws_train,
        "val_ws": ws_val,
        "train_rows": ws_train["labelled_rows"],
        "val_rows": ws_val["labelled_rows"],
        "label_provenance": "experimental_weak_supervision",
    }


def compute_train_eda_summary(
    train_rows: list[dict[str, Any]],
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
) -> dict[str, Any]:
    """Compute aggregate EDA statistics on training rows only (no PII)."""
    X = build_feature_matrix(train_rows, feature_names)
    stats: dict[str, dict[str, Any]] = {}
    constant_features: list[str] = []
    for idx, name in enumerate(feature_names):
        col = X[:, idx]
        valid = col[~np.isnan(col)]
        missing_pct = round(float(np.isnan(col).mean() * 100.0), 2) if len(col) else 0.0
        std_val = float(np.std(valid)) if len(valid) else 0.0
        if len(valid) <= 1 or std_val == 0.0:
            constant_features.append(name)
        stats[name] = {
            "missing_pct": missing_pct,
            "mean": round(float(np.mean(valid)), 4) if len(valid) else None,
            "std": round(std_val, 4) if len(valid) else None,
            "min": round(float(np.min(valid)), 4) if len(valid) else None,
            "max": round(float(np.max(valid)), 4) if len(valid) else None,
        }
    return {
        "sample_count": len(train_rows),
        "feature_count": len(feature_names),
        "feature_stats": stats,
        "constant_features": constant_features,
    }


def _rule_baseline_predict(X: np.ndarray, feature_names: tuple[str, ...]) -> np.ndarray:
    idx_ess = feature_names.index("essential_skill_coverage")
    idx_gap = feature_names.index("experience_gap")
    idx_dom = feature_names.index("domain_match")
    preds: list[str] = []
    for row in X:
        ess = row[idx_ess]
        gap = row[idx_gap]
        dom = row[idx_dom]
        if not np.isnan(ess) and ess >= 0.70 and (np.isnan(gap) or gap >= 0.0):
            preds.append("Job Ready")
        elif (not np.isnan(ess) and ess < 0.30) or (not np.isnan(gap) and gap < -2.0 and dom == 0.0):
            preds.append("Not Ready")
        else:
            preds.append("Developing")
    return np.array(preds, dtype=object)


def _evaluate_predictions(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    labels: tuple[str, ...] = READINESS_CLASSES,
) -> dict[str, Any]:
    report = classification_report(
        y_true, y_pred, labels=list(labels), output_dict=True, zero_division=0
    )
    cm = confusion_matrix(y_true, y_pred, labels=list(labels)).tolist()
    return {
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "balanced_accuracy": round(float(balanced_accuracy_score(y_true, y_pred)), 4),
        "macro_f1": round(float(f1_score(y_true, y_pred, labels=list(labels), average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(y_true, y_pred, labels=list(labels), average="weighted", zero_division=0)), 4),
        "per_class": {
            cls: {
                "precision": round(float(report[cls]["precision"]), 4),
                "recall": round(float(report[cls]["recall"]), 4),
                "f1": round(float(report[cls]["f1-score"]), 4),
                "support": int(report[cls]["support"]),
            }
            for cls in labels
        },
        "confusion_matrix": cm,
    }


def train_and_compare_models(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
    seed: int = 42,
) -> dict[str, Any]:
    """Train baselines and ML models, returning full train/val metrics and selection."""
    models: dict[str, Pipeline] = {
        "majority_baseline": Pipeline([("clf", DummyClassifier(strategy="most_frequent"))]),
        "logistic_regression": Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
                ("scaler", StandardScaler()),
                ("clf", LogisticRegression(class_weight="balanced", max_iter=1000, random_state=seed)),
            ]
        ),
        "random_forest": Pipeline(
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
        ),
        "hist_gradient_boosting": Pipeline(
            [
                (
                    "clf",
                    HistGradientBoostingClassifier(
                        max_iter=120,
                        max_depth=4,
                        min_samples_leaf=5,
                        l2_regularization=1.0,
                        class_weight="balanced",
                        random_state=seed,
                    ),
                )
            ]
        ),
    }

    results: dict[str, dict[str, Any]] = {}
    fitted_models: dict[str, Pipeline] = {}

    # Rule-based baseline
    t0 = time.perf_counter()
    rb_train = _rule_baseline_predict(X_train, feature_names)
    rb_val = _rule_baseline_predict(X_val, feature_names)
    rb_time = round(time.perf_counter() - t0, 4)
    rb_tr_m = _evaluate_predictions(y_train, rb_train)
    rb_va_m = _evaluate_predictions(y_val, rb_val)
    results["rule_based_baseline"] = {
        "train": rb_tr_m,
        "val": rb_va_m,
        "train_time_sec": rb_time,
        "overfitting_macro_f1_gap": round(rb_tr_m["macro_f1"] - rb_va_m["macro_f1"], 4),
    }

    for name, pipe in models.items():
        start = time.perf_counter()
        pipe.fit(X_train, y_train)
        elapsed = round(time.perf_counter() - start, 4)
        fitted_models[name] = pipe

        tr_pred = pipe.predict(X_train)
        va_pred = pipe.predict(X_val)
        tr_m = _evaluate_predictions(y_train, tr_pred)
        va_m = _evaluate_predictions(y_val, va_pred)
        results[name] = {
            "train": tr_m,
            "val": va_m,
            "train_time_sec": elapsed,
            "overfitting_macro_f1_gap": round(tr_m["macro_f1"] - va_m["macro_f1"], 4),
        }

    # Select best ML candidate primarily by val macro_f1, balanced_accuracy, and generalization
    ml_candidates = ("logistic_regression", "random_forest", "hist_gradient_boosting")
    best_name = max(
        ml_candidates,
        key=lambda m: (
            results[m]["val"]["macro_f1"],
            results[m]["val"]["balanced_accuracy"],
            -abs(results[m]["overfitting_macro_f1_gap"]),
        ),
    )

    return {
        "results": results,
        "fitted_models": fitted_models,
        "selected_model_name": best_name,
        "selected_model": fitted_models[best_name],
        "classes": list(READINESS_CLASSES),
    }


def export_experimental_model(
    model_name: str,
    model_pipeline: Pipeline,
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
    metrics: dict[str, Any],
    dataset_info: dict[str, Any],
    export_dir: Path = DEFAULT_EXPORT_DIR,
    seed: int = 42,
) -> Path:
    """Serialize experimental model artifacts, metadata, and model card."""
    export_dir.mkdir(parents=True, exist_ok=True)
    model_path = export_dir / "model.joblib"
    joblib.dump(model_pipeline, model_path)

    metadata = {
        "model_name": model_name,
        "experimental": True,
        "production_active": False,
        "label_provenance": dataset_info.get("label_provenance", "experimental_weak_supervision"),
        "feature_names": list(feature_names),
        "classes": list(model_pipeline.classes_),
        "random_seed": seed,
        "dataset_version": "2.0.0",
        "split_file": "Datasets/Processed/V2_Final/splits/frozen_readiness_578_splits.json",
        "train_sample_count": len(dataset_info.get("train_rows", [])),
        "val_sample_count": len(dataset_info.get("val_rows", [])),
        "frozen_test_untouched_count": dataset_info.get("frozen_test_count", 0),
        "validation_metrics": metrics.get(model_name, {}),
        "dependency_versions": {
            "scikit_learn": sklearn.__version__,
            "joblib": joblib.__version__,
            "numpy": np.__version__,
        },
        "known_limitations": [
            "Trained on experimental weak-supervision pseudo-labels; metrics reflect agreement with heuristic LFs, not human ground truth.",
            "Frozen test set remains untouched until Phase 8 after human annotation completes.",
        ],
    }
    (export_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (export_dir / "MODEL_CARD.md").write_text(
        f"""# Road2Hire V2 Experimental Job-Readiness Model Card

- **Model:** `{model_name}` (`experimental: true`, `production_active: false`)
- **Label Provenance:** `{metadata['label_provenance']}`
- **Training / Validation Samples:** `{metadata['train_sample_count']}` / `{metadata['val_sample_count']}` (frozen test `{metadata['frozen_test_untouched_count']}` untouched)
- **Validation Macro F1:** `{metadata['validation_metrics'].get('val', {}).get('macro_f1')}`
- **Validation Balanced Accuracy:** `{metadata['validation_metrics'].get('val', {}).get('balanced_accuracy')}`
- **Limitations:** Experimental model trained on weak-supervision targets while genuine human JD-readiness annotation is pending. Do not activate in production without human-labelled Phase 8 evaluation.
""",
        encoding="utf-8",
    )
    return export_dir


def predict_job_readiness(
    feature_payload: dict[str, Any],
    *,
    model_dir: Path = DEFAULT_EXPORT_DIR,
) -> dict[str, Any]:
    """Predict experimental job-specific readiness from a Phase 5 feature payload."""
    meta = json.loads((model_dir / "metadata.json").read_text(encoding="utf-8"))
    pipe: Pipeline = joblib.load(model_dir / "model.joblib")
    feature_names = tuple(meta["feature_names"])
    X = build_feature_matrix([feature_payload], feature_names)
    pred = str(pipe.predict(X)[0])
    probs = {}
    if hasattr(pipe, "predict_proba"):
        raw_probs = pipe.predict_proba(X)[0]
        probs = {str(cls): round(float(p), 4) for cls, p in zip(pipe.classes_, raw_probs)}
    return {
        "predicted_class": pred,
        "class_probabilities": probs,
        "experimental": bool(meta.get("experimental", True)),
        "label_provenance": meta.get("label_provenance"),
        "model_name": meta.get("model_name"),
    }


def run_phase7_training(
    v2_final_root: Path = DEFAULT_V2_FINAL_ROOT,
    export_dir: Path = DEFAULT_EXPORT_DIR,
    seed: int = 42,
) -> dict[str, Any]:
    """Execute full Phase 7 pipeline: load, EDA, train, compare, export, and verify reload."""
    dataset = load_v2_train_val_datasets(v2_final_root)
    eda = compute_train_eda_summary(dataset["train_rows"], SELECTED_11_FEATURES)

    X_train = build_feature_matrix(dataset["train_rows"], SELECTED_11_FEATURES)
    y_train = np.array([r["weak_readiness_label"] for r in dataset["train_rows"]], dtype=object)
    X_val = build_feature_matrix(dataset["val_rows"], SELECTED_11_FEATURES)
    y_val = np.array([r["weak_readiness_label"] for r in dataset["val_rows"]], dtype=object)

    comp = train_and_compare_models(
        X_train, y_train, X_val, y_val, feature_names=SELECTED_11_FEATURES, seed=seed
    )
    out_dir = export_experimental_model(
        comp["selected_model_name"],
        comp["selected_model"],
        feature_names=SELECTED_11_FEATURES,
        metrics=comp["results"],
        dataset_info=dataset,
        export_dir=export_dir,
        seed=seed,
    )
    reloaded = joblib.load(out_dir / "model.joblib")
    consistency_ok = bool(np.array_equal(comp["selected_model"].predict(X_val), reloaded.predict(X_val)))
    return {
        "dataset": {
            "total_records": dataset["total_records"],
            "train_raw_count": dataset["train_raw_count"],
            "val_raw_count": dataset["val_raw_count"],
            "frozen_test_count": dataset["frozen_test_count"],
            "excluded_count": dataset["excluded_count"],
            "leakage_checks": dataset["leakage_checks"],
            "label_provenance": dataset["label_provenance"],
            "train_labelled_count": len(dataset["train_rows"]),
            "val_labelled_count": len(dataset["val_rows"]),
            "train_class_distribution": dataset["train_ws"]["class_distribution"],
            "val_class_distribution": dataset["val_ws"]["class_distribution"],
        },
        "eda": eda,
        "results": comp["results"],
        "selected_model_name": comp["selected_model_name"],
        "export_dir": str(out_dir),
        "reload_consistency_ok": consistency_ok,
    }


if __name__ == "__main__":
    summary = run_phase7_training()
    print(json.dumps(summary, indent=2))
