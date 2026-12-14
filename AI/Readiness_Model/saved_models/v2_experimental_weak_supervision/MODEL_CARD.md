# Road2Hire V2 Experimental Job-Readiness Model Card

- **Model:** `random_forest` (`experimental: true`, `production_active: false`)
- **Label Provenance:** `experimental_weak_supervision`
- **Training / Validation Samples:** `150` / `28` (frozen test `87` untouched)
- **Validation Macro F1:** `0.9653`
- **Validation Balanced Accuracy:** `0.9524`
- **Limitations:** Experimental model trained on weak-supervision targets while genuine human JD-readiness annotation is pending. Do not activate in production without human-labelled Phase 8 evaluation.
