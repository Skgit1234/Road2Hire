"""Versioned JSON-serializable schema for Phase 4 Hybrid Resume-JD Matching."""

from __future__ import annotations

from typing import Any

JOB_MATCHING_SCHEMA_VERSION = "1.0.0"
ANALYSIS_MODE_JD = "job_description_hybrid_matching"
JOB_MATCHING_DISCLAIMER = (
    "Skill compatibility is a heuristic structural/semantic score over extracted skills "
    "and is not a calibrated hiring probability or trained career-readiness prediction."
)


def build_empty_match_result(
    *,
    candidate_id: str | None = None,
    job_id: str | None = None,
    job_title: str | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Return a canonical, JSON-serializable Phase 4 matching result."""
    return {
        "schema_version": JOB_MATCHING_SCHEMA_VERSION,
        "analysis_mode": ANALYSIS_MODE_JD,
        "candidate_id": candidate_id,
        "job_id": job_id,
        "job_title": job_title,
        "required_coverage": None,
        "preferred_coverage": None,
        "overall_skill_compatibility": None,
        "matched_skills": [],
        "partial_matches": [],
        "missing_required_skills": [],
        "missing_preferred_skills": [],
        "unclassified_skill_matches": [],
        "alternative_group_results": [],
        "matching_summary": {
            "total_required_units": 0,
            "total_preferred_units": 0,
            "total_unclassified_skills": 0,
            "matched_count": 0,
            "partial_count": 0,
            "missing_required_count": 0,
            "missing_preferred_count": 0,
            "scoring_weights": {"required": 0.0, "preferred": 0.0},
            "tier_breakdown": {"exact": 0, "graph": 0, "semantic": 0},
            "non_skill_requirements_for_phase5": {},
            "disclaimer": JOB_MATCHING_DISCLAIMER,
        },
        "matching_warnings": list(warnings or []),
    }


def validate_match_result(payload: dict[str, Any]) -> list[str]:
    """Return a list of schema validation errors (empty if valid)."""
    required_keys = {
        "schema_version",
        "analysis_mode",
        "candidate_id",
        "job_id",
        "job_title",
        "required_coverage",
        "preferred_coverage",
        "overall_skill_compatibility",
        "matched_skills",
        "partial_matches",
        "missing_required_skills",
        "missing_preferred_skills",
        "unclassified_skill_matches",
        "alternative_group_results",
        "matching_summary",
        "matching_warnings",
    }
    errors: list[str] = []
    missing = sorted(required_keys - set(payload.keys()))
    if missing:
        errors.append(f"Missing keys: {missing}")
    for key in ("required_coverage", "preferred_coverage", "overall_skill_compatibility"):
        val = payload.get(key)
        if val is not None and (not isinstance(val, (int, float)) or val < 0.0 or val > 1.0):
            errors.append(f"Score {key} out of [0, 1]: {val}")
    return errors
