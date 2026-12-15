# AI Readiness Model Package — Road2Hire

## Overview

The `AI/Readiness_Model/` package supports two distinct career-readiness approaches:

| Mode | Target | Model | Status |
|---|---|---|---|
| Occupation-based (M4.4–M4.5) | Canonical ESCO occupation | Logistic Regression | Existing application model; exploratory validation |
| Job-specific (Phases 7–8) | Individual job description | HistGradientBoostingClassifier | Experimental; production activation disabled |

Both use the classes **Not Ready**, **Developing**, and **Job Ready**. These are career-development indicators, not hiring decisions or probabilities of employment.

- [Job-specific readiness implementation](#7-job-specific-readiness-phases-78)
- [Training and notebook reproduction](#12-reproduction-and-environment)
- [Limitations and next steps](#14-limitations-and-next-steps)

## Existing occupation-based pipeline

The following sections preserve the original M4.4–M4.5 implementation and historical evaluation. They do not describe the new job-specific model.

```
                      ┌──────────────────────────────────────────────┐
                      │    Datasets/Processed/                       │
                      │    readiness_annotation.xlsx (N=100)         │
                      └──────────────────────┬───────────────────────┘
                                             │
                                             ▼
                               ┌───────────────────────────┐
                               │     dataset_loader.py     │
                               │  - Exclude 29 unlabeled   │
                               │  - Retain 71 labeled rows │
                               │  - Zero PII / IDs in X    │
                               └─────────────┬─────────────┘
                                             │
                                             ▼
                      ┌──────────────────────────────────────────────┐
                      │    Readiness Pipeline (model_trainer.py)     │
                      │                                              │
                      │  ┌────────────────────────────────────────┐  │
                      │  │ 1. ReadinessFeatureExtractor           │  │
                      │  │    (9 deterministic features)          │  │
                      │  └───────────────────┬────────────────────┘  │
                      │                      ▼                       │
                      │  ┌────────────────────────────────────────┐  │
                      │  │ 2. StandardScaler                      │  │
                      │  └───────────────────┬────────────────────┘  │
                      │                      ▼                       │
                      │  ┌────────────────────────────────────────┐  │
                      │  │ 3. Classifier                          │  │
                      │  │    - LogisticRegression (Primary)      │  │
                      │  │    - RandomForestClassifier            │  │
                      │  │    - DummyClassifier (Baselines)       │  │
                      │  └────────────────────────────────────────┘  │
                      └──────────────────────┬───────────────────────┘
                                             │
                                             ▼
                      ┌──────────────────────────────────────────────┐
                      │    Repeated Stratified 3-Fold CV (15 runs)   │
                      │    - Macro F1, Balanced Acc, Kappa           │
                      │    - Per-class Precision, Recall, F1         │
                      │    - Cumulative Confusion Matrix             │
                      └──────────────────────────────────────────────┘
```

---

## 1. Feature Representation

The 9 features in `ReadinessFeatureExtractor` represent multi-dimensional career readiness extracted directly from candidate resume text:

| Feature Name | Description | Source Field |
|:---|:---|:---|
| `skills_count` | Number of normalized technical skills | `skills` |
| `exp_positions_count` | Number of professional employment positions | `experience_summary` |
| `has_senior_role` | Binary flag for senior/lead/architect title keywords | `experience_summary` |
| `project_count` | Number of documented technical projects | `projects_summary` |
| `project_words` | Word count of project descriptions (detail depth) | `projects_summary` |
| `project_tech_count` | Explicit technologies mentioned in project specifications | `projects_summary` |
| `has_production_system`| Binary indicator for enterprise/production/lifecycle keywords | `projects_summary` |
| `edu_level_ordinal` | Ordinal tier: 0 (None/HSC), 1 (Bachelor/BE/BSc), 2 (Master/ME/MCA/PGP) | `education_summary` |
| `is_stem_degree` | Binary flag for STEM/Computer/IT/Engineering degree | `education_summary` |

---

## 2. Key Safeguards & Anti-Circularity

1. **Strict ID & PII Exclusion:** All candidate identifiers (`candidate_id`, `annotation_id`, `pair_id`), personal contact info, and employer/university names are stripped from $X$.
2. **Annotation Rubric Separation:** Human intermediate ratings (Columns 9–12) and reviewer commentary are completely excluded from features to prevent circular ground-truth leakage.
3. **No M3 Score Proxying:** M3 skill coverage scores and gold compatibility labels are never used as features or targets.
4. **Fold-Enclosed Preprocessing:** All feature scaling and extraction are performed inside each cross-validation training fold using `sklearn.pipeline.Pipeline`.

---

## 3. Evaluation Summary (N=71 Labeled Records)

Repeated Stratified 3-Fold Cross-Validation (3 folds × 5 repeats = 15 iterations):

| Model | Mean Macro F1 | Std Dev | Balanced Acc | Cohen's Kappa (κ) | Train Macro F1 | Overfit Delta |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|
| **dummy** | 0.3452 | ±0.0720 | 0.3531 | 0.0603 | 0.3231 | -0.0221 |
| **dummy_most_frequent** | 0.2818 | ±0.0039 | 0.3333 | 0.0000 | 0.2818 | +0.0000 |
| **logistic_regression** | **0.4814** | ±0.1443 | **0.5259** | **0.3289** | 0.8052 | +0.3238 |
| **random_forest** | **0.6375** | ±0.1415 | **0.6467** | **0.6775** | 0.9654 | +0.3279 |

---

## 4. Persisted Artifacts

Saved in `AI/Readiness_Model/saved_models/`:
- `readiness_classifier_pipeline.joblib`: Trained scikit-learn Pipeline on all 71 labeled records.
- `model_metadata.json`: Machine-readable metadata (version, target classes, feature names, empirical feature distribution statistics, cross-validation metrics, timestamp, seed, known limitations). Zero candidate PII.

---

## 5. Out-of-Distribution (OOD) Detection

Candidate profiles derived from unconstrained resumes may present feature values significantly outside the range observed in the $N=71$ training cohort. To protect against unmonitored model extrapolation, the `ReadinessOODDetector` flags anomalies based on empirical bounds and standard deviations ($|z| > 3.0$):

```python
from AI.Readiness_Model import ReadinessOODDetector, load_persisted_model

pipeline, metadata = load_persisted_model()
detector = ReadinessOODDetector.from_metadata(metadata)

# Evaluate candidate features
result = detector.detect_from_features(candidate_features_dict)
if result.is_ood:
    print(f"OOD Warnings: {result.warnings}")
    print(f"Feature-level diagnostics: {result.feature_diagnostics}")
```

### Empirical Feature Distribution ($N=71$)

| Feature | Min | Max | Mean | Std | P25 | Median | P75 | IQR | Bounds |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| `skills_count` | 0.0 | 14.0 | 6.94 | 3.32 | 5.0 | 7.0 | 9.0 | 4.0 | $[0.0, 14.0]$ |
| `exp_positions_count` | 0.0 | 4.0 | 1.34 | 1.08 | 1.0 | 1.0 | 2.0 | 1.0 | $[0.0, 4.0]$ |
| `has_senior_role` | 0.0 | 1.0 | 0.17 | 0.38 | 0.0 | 0.0 | 0.0 | 0.0 | $\{0, 1\}$ |
| `project_count` | 0.0 | 5.0 | 2.37 | 1.09 | 2.0 | 2.0 | 3.0 | 1.0 | $[0.0, 5.0]$ |
| `project_words` | 0.0 | 258.0 | 94.32 | 48.74 | 60.0 | 88.0 | 125.0 | 65.0 | $[0.0, 258.0]$ |
| `project_tech_count` | 0.0 | 16.0 | 5.66 | 3.44 | 3.0 | 5.0 | 8.0 | 5.0 | $[0.0, 16.0]$ |
| `has_production_system`| 0.0 | 1.0 | 0.44 | 0.50 | 0.0 | 0.0 | 1.0 | 1.0 | $\{0, 1\}$ |
| `edu_level_ordinal` | 1.0 | 2.0 | 1.25 | 0.44 | 1.0 | 1.0 | 1.5 | 0.5 | $[1.0, 2.0]$ |
| `is_stem_degree` | 0.0 | 1.0 | 0.86 | 0.35 | 1.0 | 1.0 | 1.0 | 0.0 | $\{0, 1\}$ |

---

## 6. M4.5 SHAP Explainability Interface

Milestone M4.5 introduces native SHAP-based local and global model explainability via `ReadinessModelExplainer`.

### Key Capabilities
- **Exact Mathematical Attribution:** Uses `shap.LinearExplainer` on scaled feature inputs with the trained `LogisticRegression` pipeline, satisfying efficiency axioms ($\text{base\_value} + \sum \phi_i = f(x)$).
- **Multiclass Support:** Decomposes signed SHAP contributions across all 3 readiness classes (`Developing`, `Job Ready`, `Not Ready`).
- **Standardized Structured Output:** Returns class probabilities, top positive/negative factors, cumulative waterfall steps, and frontend-ready visualization data.
- **Strict Governance:** SHAP values explain statistical model behavior and do NOT imply causal qualification or certification.

### Usage Example
```python
from AI.Readiness_Model import ReadinessModelExplainer

# Initialize explainer with persisted pipeline and background dataset
explainer = ReadinessModelExplainer()

# Explain an unseen candidate instance (raw evidence dict)
candidate_evidence = {
    "skills_text": "Python, Django, PostgreSQL, Docker, AWS, Git",
    "experience_text": "Senior Backend Developer at Acme Corp (4 years); Software Engineer at Globex (2 years)",
    "projects_text": "Scalable REST microservice deployed to production handling 10k requests/sec",
    "education_text": "B.Tech in Computer Science and Engineering",
}

explanation = explainer.explain_instance(candidate_evidence)

print(f"Predicted Class: {explanation['predicted_class']}")
print(f"Probabilities: {explanation['class_probabilities']}")
print(f"Summary: {explanation['explanation']['human_readable_summary']}")
print(f"Top Positive Factors: {explanation['explanation']['top_positive_factors']}")
```

### Persisted Explainability Artifacts
- `AI/Readiness_Model/saved_models/global_shap_importance.json`: Machine-readable global feature importance and class-specific signed contributions.
- `AI/Readiness_Model/shap_explainability_report.md`: Markdown summary of global feature rankings, directional dynamics, and governance guidelines.

The SHAP background is loaded separately from the training dataset and includes only rows marked `Reviewed` or `Verified` with a valid readiness label. Draft, disputed, flagged, and unlabeled rows are excluded. This filtering changes the explanation background and global-importance population only; it does not retrain the persisted model or alter predictions. The current saved model metadata reports 71 training rows, while only 19 workbook rows meet the reviewer-status rule. Its historical training loader did not filter reviewer status, so SHAP explains the existing exploratory model and does not certify the reliability of its training labels.




---

## 7. Job-specific readiness (Phases 7–8)

The new pipeline evaluates candidate evidence against an individual job description rather than only a canonical occupation. Resume extraction, ESCO normalization, pretrained MiniLM semantic embeddings and hybrid exact/graph/semantic matching provide upstream evidence. The readiness classifier consumes numerical job-specific features, not raw resume text.

```mermaid
flowchart TD
    A[Resume evidence] --> C[Hybrid skill matching]
    B[Job description requirements] --> C
    C --> D[Job-specific feature extraction]
    D --> E[Training partition]
    E --> F[Weak-supervision labels and abstention]
    F --> G[Train and compare classifiers]
    G --> H[Candidate-grouped hyperparameter search]
    H --> I[Versioned experimental model]
    D --> J[Experimental inference]
    I --> J
    J --> K[Prediction reliability and abstention]
```

The weak-supervision rules generate training targets; the classifiers are actually fitted on numerical examples. The selected model learns statistical decision boundaries rather than directly executing the labelling rules. However, overlap between rule inputs and model features limits the interpretation of its scores.

### Dataset inventory and usage

| Dataset | Records | Purpose |
|---|---:|---|
| Master candidate collection | 14,954 | Prepared candidate evidence |
| Master job collection | 3,458 | Prepared job descriptions |
| External heuristic compatibility pairs | 122,560 | Auxiliary matching data; not human readiness labels |
| Job-specific readiness pool | 578 | Feature extraction and annotation candidates |
| Legacy occupation readiness labels | 71 | Separate M4.4 model; not JD ground truth |

The prepared V2 data is stored locally under `Datasets/Processed/V2_Final/`. The 578 readiness pairs originate from the master resumes and scraped jobs. Human annotation workbooks remain pending; **0/578** genuine JD-readiness labels are available as of Phase 8. Internal training is authorized; external upload and redistribution of restricted data are not authorized.

### Frozen partitions and usable weak labels

| Partition | Raw pairs | Weak-labelled | Abstained |
|---|---:|---:|---:|
| Train | 360 | 150 | 210 (58.33%) |
| Development validation | 87 | 28 | 59 (67.82%) |
| Frozen test | 87 | Not evaluated | Not evaluated |
| Excluded for isolation | 44 | — | — |

The frozen split retains 534/578 pairs (92.4%) with reported candidate, job and duplicate-content isolation. Phase 8 cross-validation uses candidate grouping only; job isolation within CV folds is not established.

| Class | Train | Development validation |
|---|---:|---:|
| Not Ready | 79 | 18 |
| Developing | 56 | 7 |
| Job Ready | 15 | 3 |

`weak_supervision.py` implements three labelling functions with abstention and tie handling. All reported abstentions were unresolved labelling-function ties. Essential coverage was missing in 80.0% of abstained rows versus 45.3% of labelled rows. Forcing labels was rejected.

## 8. Job-specific feature representation

The upstream feature schema defines 20 features. The experimental trainer uses the following ordered subset of 11:

| Feature | Meaning |
|---|---|
| `essential_skill_coverage` | Coverage of required skills |
| `optional_skill_coverage` | Coverage of preferred skills |
| `missing_essential_count` | Missing required skills |
| `missing_optional_count` | Missing preferred skills |
| `total_candidate_skills` | Candidate skill count |
| `semantic_similarity_score` | Semantic matching evidence |
| `graph_proximity_score` | ESCO relationship evidence |
| `exact_match_count` | Exact skill matches |
| `experience_years` | Extracted experience duration |
| `experience_gap` | Candidate experience relative to JD requirement |
| `domain_match` | Candidate and job domain compatibility |

Missing evidence is distinguished from confirmed zero coverage. Learned imputation and scaling, where applicable, are fitted on training data within the model pipeline. Identifiers, reviewer annotations and sampling buckets are excluded from model inputs. The occupation-based nine-feature schema remains separate.

## 9. Phase 7 — model training

`job_readiness_trainer.py` loads training and development validation data, fits classifiers, compares results, exports an experimental pipeline and provides `predict_job_readiness()` for inference.

| Model | Purpose | Val accuracy | Val balanced accuracy | Val macro F1 | Train macro F1 |
|---|---|---:|---:|---:|---:|
| Majority baseline | Minimum reference | .6429 | .3333 | .2609 | .2300 |
| Rule-based baseline | Compare against explicit rules | .8571 | .7407 | .7397 | .7941 |
| Logistic Regression | Interpretable linear classifier | .8929 | .8571 | .8834 | .9525 |
| Random Forest | Bagged nonlinear decision trees | .9643 | .9524 | .9653 | .9849 |
| HistGradientBoosting | Sequential regularized boosted trees | .9643 | .9524 | .9653 | 1.0000 |

Random Forest was the preliminary selection due to its smaller train–validation F1 gap. XGBoost was not installed and was not used; scikit-learn HistGradientBoosting provided the boosted-tree alternative.

Phase 7 Random Forest confusion matrix (rows: weak targets; columns: predictions):

| | Not Ready | Developing | Job Ready |
|---|---:|---:|---:|
| Not Ready | 18 | 0 | 0 |
| Developing | 1 | 6 | 0 |
| Job Ready | 0 | 0 | 3 |

All metrics describe weak-target agreement, not independently validated readiness accuracy.

## 10. Phase 8 — optimization and evaluation

`phase8_optimizer.py` implements hyperparameter optimization, feature importance, ablation, robustness tests and prediction reliability. Five-fold `StratifiedGroupKFold` uses candidate IDs for grouping, with 29–32 validation rows per fold and three Job Ready samples per fold. Preprocessing and search use the training partition; the 87 frozen test records remain untouched.

| Model | CV macro F1 (mean ± SD) | Dev accuracy | Dev balanced accuracy | Dev macro F1 | Overfit gap |
|---|---:|---:|---:|---:|---:|
| Phase 7 Random Forest | .9307 ± .0746 | .9643 | .9524 | .9653 | .0196 |
| Tuned Logistic Regression | .8807 ± .0567 | .8929 | .8571 | .8834 | .0961 |
| Tuned Random Forest | .9654 ± .0291 | .9643 | .9524 | .9653 | .0347 |
| **Tuned HistGradientBoosting** | **.9952 ± .0096** | **1.0000** | **1.0000** | **1.0000** | **.0000** |

HistGradientBoosting is the selected Phase 8 experimental model. The perfect development score represents 28/28 weak-labelled examples, only one more correct prediction than the Phase 7 baseline. CV scores used for tuning are not independent estimates of final performance.

### Feature importance and circularity

Reported permutation importance (development macro F1 decrease):

| Feature | F1 decrease |
|---|---:|
| Essential skill coverage | .3174 |
| Exact match count | .2583 |
| Experience gap | .2518 |

Removing essential and optional coverage reduced baseline CV macro F1 from .9307 to .8208; the dense-zero-missing-only ablation reached .7074. This supports dependence on weak-supervision inputs, not causal evidence of readiness. Labelling functions use essential coverage, overall compatibility, experience gap, domain match and missing essential count.

## 11. Prediction reliability

Phase 8 introduces `assess_prediction_reliability` with reported default thresholds:

| Setting | Value |
|---|---:|
| `min_max_prob` | .55 |
| `min_margin` | .15 |
| `min_completeness` | .55 |

The mechanism considers class scores, the margin between leading classes and evidence completeness. Invalid empty payloads return `invalid_payload_abstain` with `should_abstain=True`. All 11 reported synthetic robustness scenarios passed. Class probabilities are uncalibrated; thresholds are experimental, not validated confidence guarantees. Full job-specific OOD and SHAP integration is pending Phase 9. The legacy OOD detector and linear SHAP explainer described above are not automatically applicable to the new tree model.

## 12. Reproduction and environment

Use the Road2Hire repository root and its local Windows Python virtual environment. Core training uses NumPy, Pandas, scikit-learn and Joblib; notebook execution uses Matplotlib, nbformat, nbconvert and ipykernel. JupyterLab is optional for interactive viewing. Phase 7 reported scikit-learn 1.9.1, joblib 1.6.0, NumPy 2.5.4 and Pandas 3.1.1; consult the environment and dependency manifests for actual installed versions.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install matplotlib nbformat nbconvert ipykernel jupyterlab
.\.venv\Scripts\python.exe -m AI.Readiness_Model.job_readiness_trainer
.\.venv\Scripts\python.exe -m AI.Readiness_Model.phase8_optimizer
```

These commands require the authorized prepared datasets and existing feature/split artifacts. Retraining may update timing metadata and local model artifacts.

Open the existing notebook locally:

```powershell
.\.venv\Scripts\python.exe -m jupyterlab
```

Navigate to `Notebooks/Road2Hire_Model_Training.ipynb`. It contains Phase 7 training and Phase 8 optimization sections (32 cells), with reported clean-kernel execution and genuine aggregate outputs. To execute non-interactively:

```powershell
.\.venv\Scripts\python.exe -m jupyter nbconvert --to notebook --execute --inplace Notebooks/Road2Hire_Model_Training.ipynb
```

Do not upload restricted datasets to Colab or commit private candidate data. Privacy checks on notebook outputs do not by themselves establish redistribution rights.

## 13. Artifacts and verification

| Path (relative to `AI/Readiness_Model/`) | Purpose |
|---|---|
| `weak_supervision.py` | Experimental label generation |
| `job_readiness_trainer.py` | Phase 7 training and inference |
| `phase8_optimizer.py` | Phase 8 optimization and reliability |
| `saved_models/v2_experimental_weak_supervision/` | Phase 7 Random Forest artifacts |
| `saved_models/v2_phase8_experimental/` | Phase 8 HistGradientBoosting artifacts |

Each experimental artifact directory contains `metadata.json`, `MODEL_CARD.md` and a locally generated `model.joblib`. Model binaries derived from restricted datasets remain local. Both experimental versions have `experimental: true` and `production_active: false`. Existing occupation-based artifacts are preserved.

```powershell
.\.venv\Scripts\python.exe -m pytest Tests/AI/test_phase7_model_training.py Tests/AI/test_phase8_model_optimization.py -v
.\.venv\Scripts\python.exe -m pytest Tests/AI -q
.\.venv\Scripts\python.exe -m pip check
git diff --check
```

Reported Phase 8 verification: **405 AI tests passed**, 11 synthetic scenarios passed, notebook execution succeeded, dependency and diff checks passed. Phase 7 and Phase 8 commits: `43cab95` and `b4073dc`, respectively, on `ai/pipeline-improvements`.

## 14. Limitations and next steps

- No genuine human JD-readiness labels are available; independent evaluation and production activation are NO-GO.
- Weak labels are circular with some input features, and high abstention limits coverage of the candidate population.
- Development validation contains only 28 labelled examples, including three Job Ready examples.
- Candidate-grouped CV does not establish job isolation within folds; the frozen train/validation/test partitions remain separate.
- Probabilities are uncalibrated and must not be represented as hiring probabilities.
- Phase 9: job-specific SHAP explainability, OOD integration and personalized learning roadmap.
- Phase 10: final pipeline integration, end-to-end verification and documentation.

This README documents implementation through Phase 10. Phases 9–10 added job-specific TreeSHAP explainability (`job_shap_explainer.py`), training-only OOD detection (`job_ood_detector.py`), and unified opt-in integration via `AI.Pipeline.analyze_resume_for_job(enable_experimental_readiness=False)`. Independent human-labelled evaluation and production activation remain NO-GO until human JD-readiness annotations complete. The original occupation-based evaluation and SHAP results are historical and must not be compared directly with the weakly supervised job-specific metrics.
