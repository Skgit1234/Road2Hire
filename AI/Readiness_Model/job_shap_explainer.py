"""Job-specific SHAP explainability for the Phase 8 HistGradientBoostingClassifier."""

from __future__ import annotations

from typing import Any

import numpy as np
import shap

from AI.Readiness_Model.job_ood_detector import (
    JobSpecificOODDetector,
    predict_with_ood_and_reliability,
)
from AI.Readiness_Model.job_readiness_trainer import (
    SELECTED_11_FEATURES,
    build_feature_matrix,
)
from AI.Readiness_Model.phase8_optimizer import assess_prediction_reliability


class JobReadinessSHAPExplainer:
    """Multiclass TreeSHAP explainer preserving exact 11-feature ordering."""

    def __init__(
        self,
        model_pipeline: Any,
        X_train: np.ndarray,
        *,
        feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
        ood_detector: JobSpecificOODDetector | None = None,
    ) -> None:
        self.pipeline = model_pipeline
        self.feature_names = tuple(feature_names)
        self.clf = model_pipeline.named_steps["clf"] if hasattr(model_pipeline, "named_steps") else model_pipeline
        self.classes = [str(c) for c in self.clf.classes_]
        self.explainer = shap.TreeExplainer(self.clf)
        self.ood_detector = ood_detector
        if self.ood_detector is None:
            self.ood_detector = JobSpecificOODDetector(feature_names=self.feature_names).fit(X_train)
        self._X_train = X_train

    def compute_global_importance(self) -> dict[str, Any]:
        """Compute training-only mean |SHAP| global and per-class feature importance."""
        sv = self.explainer(self._X_train)
        vals = sv.values  # (n_train, n_features, n_classes)
        overall = np.mean(np.abs(vals), axis=(0, 2))
        per_class: dict[str, dict[str, float]] = {}
        for c_idx, cls_name in enumerate(self.classes):
            cls_imp = np.mean(np.abs(vals[:, :, c_idx]), axis=0)
            per_class[cls_name] = {
                name: round(float(cls_imp[i]), 4)
                for i, name in enumerate(self.feature_names)
            }
        ranked = sorted(
            [
                {"feature": name, "mean_abs_shap": round(float(overall[i]), 4)}
                for i, name in enumerate(self.feature_names)
            ],
            key=lambda x: x["mean_abs_shap"],
            reverse=True,
        )
        return {
            "sample_count": int(self._X_train.shape[0]),
            "classes": self.classes,
            "global_importance": ranked,
            "per_class_importance": per_class,
        }

    def explain(self, feature_payload: dict[str, Any]) -> dict[str, Any]:
        """Generate multiclass SHAP explanation, additivity check, and reliability status."""
        if self.ood_detector is not None:
            rel = predict_with_ood_and_reliability(
                self.pipeline, self.ood_detector, feature_payload, feature_names=self.feature_names
            )
        else:
            rel = assess_prediction_reliability(
                self.pipeline, feature_payload, feature_names=self.feature_names
            )

        if rel["reliability_status"] == "invalid_payload_abstain":
            return {
                "predicted_class": None,
                "raw_model_scores": {},
                "class_probabilities": {},
                "reliability": rel,
                "shap_base_values": {},
                "shap_contributions": {},
                "top_positive_factors": [],
                "top_negative_factors": [],
                "waterfall_data": {},
                "additivity_check": {"verified": False, "max_abs_error": None},
                "human_readable_summary": "Explanation unavailable: invalid or empty feature payload.",
            }

        feats = feature_payload.get("features") or {}
        X_row = build_feature_matrix([feats], self.feature_names)
        sv = self.explainer(X_row)
        # sv.values: (1, n_features, n_classes), sv.base_values: (1, n_classes)
        vals = sv.values[0]
        bases = sv.base_values[0]
        raw_scores = self.clf.decision_function(X_row)[0]
        reconstructed = bases + vals.sum(axis=0)
        max_err = float(np.max(np.abs(reconstructed - raw_scores)))

        pred_cls = rel["predicted_class"]
        pred_idx = self.classes.index(pred_cls)

        contributions_by_class: dict[str, list[dict[str, Any]]] = {}
        waterfall_by_class: dict[str, dict[str, Any]] = {}
        for c_idx, cls_name in enumerate(self.classes):
            items = []
            for f_idx, f_name in enumerate(self.feature_names):
                raw_v = feats.get(f_name)
                items.append(
                    {
                        "feature": f_name,
                        "value": float(raw_v) if raw_v is not None else None,
                        "shap_value": round(float(vals[f_idx, c_idx]), 4),
                    }
                )
            items.sort(key=lambda x: abs(x["shap_value"]), reverse=True)
            contributions_by_class[cls_name] = items
            waterfall_by_class[cls_name] = {
                "base_value": round(float(bases[c_idx]), 4),
                "raw_score": round(float(raw_scores[c_idx]), 4),
                "features": [x["feature"] for x in items],
                "shap_values": [x["shap_value"] for x in items],
            }

        pred_items = contributions_by_class[pred_cls]
        top_pos = [x for x in pred_items if x["shap_value"] > 0][:3]
        top_neg = [x for x in pred_items if x["shap_value"] < 0][:3]

        pos_txt = ", ".join(f"{x['feature']} (+{x['shap_value']:.3f})" for x in top_pos) or "none"
        neg_txt = ", ".join(f"{x['feature']} ({x['shap_value']:.3f})" for x in top_neg) or "none"
        warn_prefix = (
            "[ABSTAINED / LOW RELIABILITY] "
            if rel["should_abstain"]
            else "[Experimental Weak-Supervision Model] "
        )
        summary = (
            f"{warn_prefix}Predicted class '{pred_cls}' "
            f"(uncalibrated score={rel['class_probabilities'].get(pred_cls, 0.0):.2f}). "
            f"Top supporting factors: {pos_txt}. Opposing factors: {neg_txt}."
        )

        return {
            "predicted_class": pred_cls,
            "raw_model_scores": {
                cls_name: round(float(raw_scores[i]), 4)
                for i, cls_name in enumerate(self.classes)
            },
            "class_probabilities": rel["class_probabilities"],
            "reliability": rel,
            "shap_base_values": {
                cls_name: round(float(bases[i]), 4)
                for i, cls_name in enumerate(self.classes)
            },
            "shap_contributions": contributions_by_class,
            "top_positive_factors": top_pos,
            "top_negative_factors": top_neg,
            "waterfall_data": waterfall_by_class[pred_cls],
            "additivity_check": {
                "verified": max_err < 1e-6,
                "max_abs_error": max_err,
            },
            "human_readable_summary": summary,
        }
