"""Public Python entry point for Road2Hire Job Description parsing."""

from __future__ import annotations

from typing import Any

from AI.Job_Description_Processing.jd_schema import build_empty_jd_output
from AI.Job_Description_Processing.requirement_extractor import extract_job_requirements


def parse_job_description(
    job_description: str,
    *,
    job_id: str | None = None,
    job_title: str | None = None,
    taxonomy: Any = None,
    matcher: Any = None,
) -> dict[str, Any]:
    """Parse raw job description text into the canonical structured JD schema."""
    if not isinstance(job_description, str):
        return build_empty_jd_output(
            job_id=job_id,
            job_title=job_title,
            extraction_status="invalid_input",
            warnings=[f"Expected string job_description, got {type(job_description).__name__}."],
        )

    cleaned = job_description.strip()
    if not cleaned:
        return build_empty_jd_output(
            job_id=job_id,
            job_title=job_title,
            extraction_status="empty_input",
            warnings=["Job description text is empty or whitespace-only."],
        )

    return extract_job_requirements(
        cleaned,
        job_id=job_id,
        job_title=job_title,
        taxonomy=taxonomy,
        matcher=matcher,
    )
