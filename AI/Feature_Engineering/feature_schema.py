"""Versioned feature schema and leakage safeguards for Phase 5 job-specific features."""

from __future__ import annotations

from typing import Any

JOB_FEATURE_SCHEMA_VERSION = "1.0.0"
V2_CORE_SCHEMA_VERSION = "2.0.0"

# Exact 13 features from Datasets/Processed/V2_Final/metadata/feature_schema.json
V2_CORE_FEATURE_NAMES: tuple[str, ...] = (
    "essential_skill_coverage",
    "optional_skill_coverage",
    "semantic_similarity_score",
    "graph_proximity_score",
    "missing_essential_count",
    "missing_optional_count",
    "total_candidate_skills",
    "experience_years",
    "experience_gap",
    "education_match",
    "seniority_match",
    "domain_match",
    "ood_distance_feature",
)

# Extended job-specific feature vector (V2 core 13 first, then Phase 5 alignment extensions)
JOB_READINESS_FEATURE_NAMES: tuple[str, ...] = V2_CORE_FEATURE_NAMES + (
    "overall_skill_compatibility",
    "certification_match",
    "skill_specific_experience_met",
    "alternative_group_satisfied_ratio",
    "exact_match_count",
    "graph_match_count",
    "semantic_match_count",
)

# Keys that must NEVER appear inside predictive features
LEAKAGE_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "human_readiness_label",
        "adjudicated_final_label",
        "annotation_justification",
        "supporting_evidence",
        "reviewer_id",
        "review_status",
        "candidate_id",
        "job_id",
        "pair_id",
        "split",
        "sampling_bucket",
        "sampling_strategy",
        "name",
        "email",
        "phone",
    }
)


def validate_feature_payload(payload: dict[str, Any]) -> list[str]:
    """Validate structure, ordering, ranges, and anti-leakage guarantees."""
    errors: list[str] = []
    names = payload.get("feature_names")
    feats = payload.get("features")
    vec = payload.get("feature_vector")

    if tuple(names or []) != JOB_READINESS_FEATURE_NAMES:
        errors.append("feature_names does not match canonical JOB_READINESS_FEATURE_NAMES ordering.")
    if not isinstance(feats, dict) or tuple(feats.keys()) != JOB_READINESS_FEATURE_NAMES:
        errors.append("features dict keys do not match canonical ordering.")
    if not isinstance(vec, list) or len(vec) != len(JOB_READINESS_FEATURE_NAMES):
        errors.append("feature_vector length mismatch.")
    if isinstance(feats, dict) and (set(feats.keys()) & LEAKAGE_FORBIDDEN_KEYS):
        errors.append(f"Forbidden leakage key found in features: {set(feats.keys()) & LEAKAGE_FORBIDDEN_KEYS}")

    # Bounds checks for non-null values
    if isinstance(feats, dict):
        for unit_key in (
            "essential_skill_coverage",
            "optional_skill_coverage",
            "semantic_similarity_score",
            "graph_proximity_score",
            "education_match",
            "seniority_match",
            "overall_skill_compatibility",
            "certification_match",
            "skill_specific_experience_met",
            "alternative_group_satisfied_ratio",
        ):
            val = feats.get(unit_key)
            if val is not None and not (0.0 <= float(val) <= 1.0):
                errors.append(f"{unit_key} out of [0, 1]: {val}")
        for count_key in (
            "missing_essential_count",
            "missing_optional_count",
            "total_candidate_skills",
            "exact_match_count",
            "graph_match_count",
            "semantic_match_count",
        ):
            val = feats.get(count_key)
            if val is None or int(val) < 0:
                errors.append(f"{count_key} must be >= 0, got {val}")
        if feats.get("domain_match") not in (0, 1):
            errors.append(f"domain_match must be 0 or 1, got {feats.get('domain_match')}")
    return errors
