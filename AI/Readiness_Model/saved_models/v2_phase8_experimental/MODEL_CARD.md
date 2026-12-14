# Road2Hire V2 Phase 8 Experimental Model Card

- **Selected Model:** `tuned_hist_gradient_boosting` (`experimental: true`, `production_active: false`)
- **Label Provenance:** `experimental_weak_supervision`
- **CV Strategy:** `StratifiedGroupKFold(n_splits=5, group=candidate_id)`
- **5-Fold CV Macro F1:** `0.9952 ± 0.0096`
- **Development Val Macro F1:** `1.0` | **Balanced Accuracy:** `1.0`
- **Reliability Policy:** Uncalibrated probabilities; abstains when `evidence_completeness < 0.55`, `max_probability < 0.55`, or `confidence_margin < 0.15`.
- **Limitations:** Trained on experimental weak-supervision targets (`n=150`); frozen test (`n=87`) untouched until genuine human labels complete.
