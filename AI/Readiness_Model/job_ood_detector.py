"""Job-specific Out-of-Distribution (OOD) detection fitted on training data only."""

from __future__ import annotations

from typing import Any

import numpy as np

from AI.Readiness_Model.job_readiness_trainer import (
    SELECTED_11_FEATURES,
    build_feature_matrix,
)
from AI.Readiness_Model.phase8_optimizer import assess_prediction_reliability


class JobSpecificOODDetector:
    """Detect out-of-range features, unusual combinations, and sparse evidence."""

    def __init__(
        self,
        *,
        feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
        z_threshold: float = 3.0,
        min_completeness: float = 0.55,
    ) -> None:
        self.feature_names = tuple(feature_names)
        self.z_threshold = float(z_threshold)
        self.min_completeness = float(min_completeness)
        self.feature_stats: dict[str, dict[str, Any]] = {}
        self.distance_threshold: float | None = None
        self._medians: np.ndarray | None = None
        self._stds: np.ndarray | None = None
        self._centroid: np.ndarray | None = None
        self.is_fitted: bool = False

    def fit(self, X_train: np.ndarray) -> JobSpecificOODDetector:
        """Fit univariate bounds and multivariate centroid exclusively on X_train."""
        if X_train.ndim != 2 or X_train.shape[1] != len(self.feature_names):
            raise ValueError(
                f"Expected X_train shape (n, {len(self.feature_names)}), got {X_train.shape}"
            )

        medians = np.zeros(len(self.feature_names), dtype=np.float64)
        stds = np.ones(len(self.feature_names), dtype=np.float64)
        self.feature_stats = {}

        for idx, name in enumerate(self.feature_names):
            col = X_train[:, idx]
            valid = col[~np.isnan(col)]
            if len(valid) == 0:
                self.feature_stats[name] = {
                    "min": None,
                    "max": None,
                    "mean": None,
                    "std": None,
                    "median": None,
                    "is_constant": True,
                }
                continue
            med = float(np.median(valid))
            std = float(np.std(valid))
            is_const = std < 1e-9
            medians[idx] = med
            stds[idx] = 1.0 if is_const else std
            self.feature_stats[name] = {
                "min": round(float(np.min(valid)), 4),
                "max": round(float(np.max(valid)), 4),
                "mean": round(float(np.mean(valid)), 4),
                "std": round(std, 4),
                "median": round(med, 4),
                "is_constant": is_const,
            }

        # Median-imputed standardized training matrix for multivariate combination distance
        X_imp = X_train.copy()
        for idx in range(len(self.feature_names)):
            mask = np.isnan(X_imp[:, idx])
            X_imp[mask, idx] = medians[idx]
        Z = (X_imp - medians) / stds
        centroid = np.mean(Z, axis=0)
        dists = np.linalg.norm(Z - centroid, axis=1)

        self._medians = medians
        self._stds = stds
        self._centroid = centroid
        self.distance_threshold = round(float(np.percentile(dists, 99)), 4) if len(dists) else None
        self.is_fitted = True
        return self

    def detect(self, feature_payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a single feature payload for OOD bounds, combinations, and completeness."""
        if not self.is_fitted:
            raise RuntimeError("JobSpecificOODDetector must be fitted on training data before detect().")

        feats = feature_payload.get("features") if isinstance(feature_payload, dict) else None
        if not isinstance(feats, dict) or not feats:
            return {
                "is_ood": True,
                "ood_reasons": ["Invalid or empty feature payload."],
                "multivariate_distance": None,
                "distance_threshold": self.distance_threshold,
                "evidence_completeness": 0.0,
                "feature_diagnostics": {},
            }

        X_row = build_feature_matrix([feats], self.feature_names)[0]
        non_null = int(np.sum(~np.isnan(X_row)))
        completeness = round(non_null / len(self.feature_names), 4)

        reasons: list[str] = []
        diagnostics: dict[str, dict[str, Any]] = {}
        if completeness < self.min_completeness:
            reasons.append(f"Insufficient evidence: completeness={completeness:.2f} < {self.min_completeness}")

        for idx, name in enumerate(self.feature_names):
            val = X_row[idx]
            st = self.feature_stats[name]
            if np.isnan(val):
                diagnostics[name] = {"value": None, "is_missing": True, "z_score": None, "out_of_bounds": False}
                continue
            f_val = float(val)
            oob = False
            z_val: float | None = None
            if st["min"] is not None and (f_val < st["min"] or f_val > st["max"]):
                oob = True
                reasons.append(f"{name}={f_val} outside training range [{st['min']}, {st['max']}]")
            if st["std"] is not None and not st["is_constant"]:
                z_val = round(abs((f_val - st["mean"]) / st["std"]), 4)
                if z_val > self.z_threshold:
                    reasons.append(f"{name} |z|={z_val} > {self.z_threshold}")
            elif st["is_constant"] and st["median"] is not None and abs(f_val - st["median"]) > 1e-6:
                oob = True
                reasons.append(f"{name}={f_val} differs from constant training value {st['median']}")

            diagnostics[name] = {
                "value": round(f_val, 4),
                "is_missing": False,
                "z_score": z_val,
                "out_of_bounds": oob,
            }

        # Multivariate distance over median-imputed standardized vector
        assert self._medians is not None and self._stds is not None and self._centroid is not None
        x_imp = np.where(np.isnan(X_row), self._medians, X_row)
        z_vec = (x_imp - self._medians) / self._stds
        mv_dist = round(float(np.linalg.norm(z_vec - self._centroid)), 4)
        if self.distance_threshold is not None and mv_dist > self.distance_threshold:
            reasons.append(f"Unusual feature combination: multivariate_distance={mv_dist} > {self.distance_threshold}")

        return {
            "is_ood": len(reasons) > 0,
            "ood_reasons": reasons,
            "multivariate_distance": mv_dist,
            "distance_threshold": self.distance_threshold,
            "evidence_completeness": completeness,
            "feature_diagnostics": diagnostics,
        }


def predict_with_ood_and_reliability(
    model: Any,
    ood_detector: JobSpecificOODDetector,
    feature_payload: dict[str, Any],
    *,
    feature_names: tuple[str, ...] = SELECTED_11_FEATURES,
) -> dict[str, Any]:
    """Combine Phase 8 prediction reliability with Phase 9 OOD diagnostics."""
    rel = assess_prediction_reliability(model, feature_payload, feature_names=feature_names)
    ood = ood_detector.detect(feature_payload)

    combined_abstain = bool(rel["should_abstain"] or ood["is_ood"])
    reasons = list(rel.get("abstention_reasons") or []) + list(ood.get("ood_reasons") or [])
    if rel["reliability_status"] == "invalid_payload_abstain":
        status = "invalid_payload_abstain"
    elif ood["is_ood"] and ood["evidence_completeness"] < ood_detector.min_completeness:
        status = "insufficient_evidence_abstain"
    elif ood["is_ood"]:
        status = "ood_abstain"
    else:
        status = rel["reliability_status"]

    return {
        **rel,
        "ood": ood,
        "should_abstain": combined_abstain,
        "reliability_status": status,
        "abstention_reasons": reasons,
    }
