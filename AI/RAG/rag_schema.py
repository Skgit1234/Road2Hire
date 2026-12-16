"""Unified, strict-JSON-serializable response schema for Road2Hire RAG (Phase 17)."""

from __future__ import annotations

import json
import math
import re
from typing import Any

RAG_RESPONSE_SCHEMA_VERSION = "1.0.0"
RAG_PIPELINE_VERSION = "1.0.0"

VALID_RAG_STATUSES: frozenset[str] = frozenset(
    {
        "success",
        "success_with_warnings",
        "insufficient_evidence",
        "unsupported_request",
        "invalid_input",
        "llm_unavailable",
        "kb_unavailable",
        "stale_index",
        "generation_timeout",
        "internal_error",
    }
)

REQUIRED_RAG_RESPONSE_FIELDS: tuple[str, ...] = (
    "schema_version",
    "pipeline_version",
    "status",
    "session_id",
    "intent",
    "answer",
    "used_assessment_context",
    "assessment_evidence",
    "sources",
    "structured_roadmap",
    "retrieval_metadata",
    "generation_metadata",
    "warnings",
    "limitations",
    "timings",
)

_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")


def sanitize_json_value(obj: Any) -> Any:
    """Recursively convert NaN/Infinity to None and ensure strict JSON compatibility."""
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {str(k): sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json_value(v) for v in obj]
    return obj


def redact_private_paths(text: str) -> str:
    """Redact local filesystem paths from user-visible warnings or answers."""
    if not isinstance(text, str):
        return ""
    return _WINDOWS_PATH_RE.sub("[local-path-redacted]", text)


def validate_structured_roadmap(roadmap: dict[str, Any] | None) -> list[str]:
    """Validate structured roadmap payload; returns list of errors (empty if valid)."""
    if roadmap is None:
        return []
    if not isinstance(roadmap, dict):
        return ["structured_roadmap must be a dict or null."]
    errors: list[str] = []
    for key in (
        "target_role",
        "estimated_duration",
        "study_time_assumptions",
        "ordered_stages",
        "capstone_project",
        "advisory_disclaimer",
    ):
        if key not in roadmap:
            errors.append(f"Missing roadmap field: {key}")
    stages = roadmap.get("ordered_stages")
    if not isinstance(stages, list) or not stages:
        errors.append("ordered_stages must be a non-empty list.")
    else:
        for idx, st in enumerate(stages, 1):
            if not isinstance(st, dict):
                errors.append(f"Stage {idx} must be a dict.")
                continue
            if not st.get("skills_covered"):
                errors.append(f"Stage {idx} missing skills_covered.")
            if not st.get("milestones"):
                errors.append(f"Stage {idx} missing milestones.")
    weeks = roadmap.get("ordered_weeks")
    total_hrs = roadmap.get("total_study_hours")
    if isinstance(weeks, list) and weeks and isinstance(total_hrs, (int, float)):
        alloc_sum = round(sum(float(w.get("allocated_hours") or 0.0) for w in weeks if isinstance(w, dict)), 1)
        if abs(alloc_sum - float(total_hrs)) > 0.5:
            errors.append(f"Weekly allocated hours ({alloc_sum}) do not match total_study_hours ({total_hrs}).")
    return errors


def build_canonical_rag_response(
    *,
    status: str,
    session_id: str | None,
    intent: str,
    answer: str,
    used_assessment_context: bool,
    assessment_evidence: dict[str, Any] | None = None,
    sources: list[dict[str, Any]] | None = None,
    structured_roadmap: dict[str, Any] | None = None,
    retrieval_metadata: dict[str, Any] | None = None,
    generation_metadata: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    limitations: list[str] | None = None,
    timings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a canonical, strict-JSON-serializable Phase 17 RAG response."""
    norm_status = status if status in VALID_RAG_STATUSES else "internal_error"
    clean_warnings = [redact_private_paths(str(w)) for w in (warnings or []) if str(w).strip()]
    clean_limitations = [str(l) for l in (limitations or []) if str(l).strip()]

    payload = {
        "schema_version": RAG_RESPONSE_SCHEMA_VERSION,
        "pipeline_version": RAG_PIPELINE_VERSION,
        "status": norm_status,
        "session_id": session_id,
        "intent": intent or "general_career",
        "answer": redact_private_paths(str(answer or "")),
        "used_assessment_context": bool(used_assessment_context),
        "assessment_evidence": assessment_evidence if assessment_evidence is not None else None,
        "sources": list(sources or []),
        "structured_roadmap": structured_roadmap,
        "retrieval_metadata": retrieval_metadata if retrieval_metadata is not None else None,
        "generation_metadata": generation_metadata if generation_metadata is not None else None,
        "warnings": list(dict.fromkeys(clean_warnings)),
        "limitations": list(dict.fromkeys(clean_limitations)),
        "timings": timings or {},
    }
    return sanitize_json_value(payload)


def validate_rag_response(response: dict[str, Any]) -> list[str]:
    """Validate a Phase 17 RAG response against schema & strict JSON rules."""
    if not isinstance(response, dict):
        return ["Response must be a dict."]
    errors: list[str] = []
    for field in REQUIRED_RAG_RESPONSE_FIELDS:
        if field not in response:
            errors.append(f"Missing required field: {field}")
    if response.get("status") not in VALID_RAG_STATUSES:
        errors.append(f"Invalid status: {response.get('status')!r}")
    if not isinstance(response.get("answer"), str):
        errors.append("Field 'answer' must be a string.")
    if not isinstance(response.get("used_assessment_context"), bool):
        errors.append("Field 'used_assessment_context' must be a bool.")
    if not isinstance(response.get("sources"), list):
        errors.append("Field 'sources' must be a list.")
    if not isinstance(response.get("warnings"), list):
        errors.append("Field 'warnings' must be a list.")
    if not isinstance(response.get("limitations"), list):
        errors.append("Field 'limitations' must be a list.")

    errors.extend(validate_structured_roadmap(response.get("structured_roadmap")))

    try:
        json.dumps(response, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"Response is not strictly JSON-serializable: {exc}")

    return errors
