# Road2Hire V2 — Human Readiness Annotation Guidelines

## Purpose
These guidelines govern independent human labeling of the **578 candidate–job description pairs** in `Datasets/Processed/V2_Final/annotations/readiness_annotation.xlsx`. Labels produced here serve as the ground truth for Phase 7 supervised readiness modeling.

## Blind Review & Anti-Bias Rules
1. **No AI / Score Assistance:** Reviewers must **never** view or use model compatibility scores, heuristic sampling buckets (`likely_strong`, `partial`, `borderline`, `likely_weak`), or fixed coverage thresholds to choose or suggest labels.
2. **Independent Evaluation:** Evaluate only the candidate evidence (skills, experience, education, certifications, projects) against the job description requirements in the workbook.
3. **Allow Uncertainty:** If evidence in the resume or job description is insufficient or genuinely ambiguous, leave `Human Readiness Label` blank or mark `Review Status = needs_adjudication` rather than guessing.
4. **No Automated Tie-Breaking:** Disagreements between two reviewers on overlap pairs must be resolved by human adjudication in `Adjudicated Final Label`, never by model predictions.

---

## Readiness Class Definitions

### 1. `Job Ready`
- **Required Skills:** Candidate demonstrates strong, direct evidence of all or nearly all core required skills in the JD.
- **Relevant Experience:** Candidate's prior roles and non-overlapping duration meet or closely align with the JD's experience expectations.
- **Education & Certifications:** Candidate satisfies explicit mandatory education or certification requirements (when stated in the JD).
- **Critical Gaps:** No critical blocking skill gaps remain; only minor preferred/nice-to-have skills may be missing.

### 2. `Developing`
- **Required Skills:** Candidate demonstrates foundational or partial alignment with core required skills (or closely related transferable technologies).
- **Relevant Experience:** Candidate has relevant background or adjacent domain experience, though seniority or duration may fall somewhat short of JD expectations.
- **Critical Gaps:** One or more important required skills or credentials are missing, making targeted upskilling necessary before full readiness.

### 3. `Not Ready`
- **Required Skills:** Candidate lacks most core required skills for the target job description.
- **Relevant Experience & Alignment:** Candidate's domain, seniority, or technical background does not align with the JD's core responsibilities.
- **Critical Gaps:** Substantial foundational skill and/or experience gaps exist across primary requirements.

---

## Required Annotation Fields
- `Human Readiness Label`: `Job Ready`, `Developing`, or `Not Ready`
- `Annotation Justification`: Concise rationale explaining why the evidence supports the chosen class
- `Supporting Evidence`: Specific skills, roles, years, or credentials cited from the candidate record and JD
- `Review Status`: `pending_review`, `completed`, `needs_adjudication`, or `adjudicated`
