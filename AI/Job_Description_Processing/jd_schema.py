"""Versioned JSON-serializable schema for Road2Hire Job Description extraction."""

from __future__ import annotations

from typing import Any

JD_SCHEMA_VERSION = "1.0.0"

VALID_DOMAINS = (
    "software_development",
    "data_science_analytics",
    "ai_ml",
    "cloud_devops",
    "cybersecurity",
    "qa_testing",
    "other",
)

VALID_SENIORITIES = (
    "entry",
    "junior",
    "mid",
    "senior",
    "lead",
    "unspecified",
)

VALID_EXTRACTION_STATUSES = (
    "completed",
    "partial",
    "empty_input",
    "invalid_input",
)

VALID_REQUIREMENT_CATEGORIES = ("required", "preferred", "unclassified")


def build_empty_jd_output(
    *,
    job_id: str | None = None,
    job_title: str | None = None,
    extraction_status: str = "completed",
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Return a canonical, JSON-serializable JD extraction payload with default nulls/lists."""
    return {
        "schema_version": JD_SCHEMA_VERSION,
        "job_id": job_id,
        "job_title": job_title,
        "domain": "other",
        "seniority": "unspecified",
        "required_skills": [],
        "preferred_skills": [],
        "unclassified_skills": [],
        "experience_requirements": {
            "min_years": None,
            "max_years": None,
            "raw_mentions": [],
            "skill_specific": [],
            "negated_mentions": [],
        },
        "education_requirements": {
            "minimum_level": None,
            "fields_of_study": [],
            "raw_mentions": [],
            "is_required": None,
        },
        "certifications": [],
        "responsibilities": [],
        "alternative_requirement_groups": [],
        "extraction_status": extraction_status,
        "extraction_warnings": list(warnings or []),
    }


def validate_jd_output(payload: dict[str, Any]) -> list[str]:
    """Return a list of schema validation errors (empty if valid)."""
    errors: list[str] = []
    required_keys = {
        "schema_version",
        "job_id",
        "job_title",
        "domain",
        "seniority",
        "required_skills",
        "preferred_skills",
        "unclassified_skills",
        "experience_requirements",
        "education_requirements",
        "certifications",
        "responsibilities",
        "alternative_requirement_groups",
        "extraction_status",
        "extraction_warnings",
    }
    missing = sorted(required_keys - set(payload.keys()))
    if missing:
        errors.append(f"Missing keys: {missing}")
    if payload.get("domain") not in VALID_DOMAINS:
        errors.append(f"Invalid domain: {payload.get('domain')}")
    if payload.get("seniority") not in VALID_SENIORITIES:
        errors.append(f"Invalid seniority: {payload.get('seniority')}")
    if payload.get("extraction_status") not in VALID_EXTRACTION_STATUSES:
        errors.append(f"Invalid extraction_status: {payload.get('extraction_status')}")
    return errors
