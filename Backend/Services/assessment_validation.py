"""Validation for the job-specific assessment output consumed by Road2Hire."""

from __future__ import annotations

import math
from typing import Any

from AI.Job_Description_Processing import validate_jd_output
from AI.Job_Matching import validate_match_result

SUCCESSFUL_ASSESSMENT_STATUSES = frozenset({"success", "success_with_warnings"})
ERROR_ASSESSMENT_STATUS = "error"

_SUCCESS_FIELDS = {
    "candidate_profile": dict,
    "job_requirements": dict,
    "skill_gap": dict,
    "features": dict,
    "readiness_prediction": dict,
    "knowledge_graph": dict,
    "learning_roadmap": dict,
    "warnings": list,
    "limitations": list,
    "timings": dict,
}

_ERROR_FIELDS = {
    "error": dict,
    "candidate_profile": dict,
    "job_requirements": dict,
    "warnings": list,
    "limitations": list,
}


def _validate_common_fields(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("schema_version", "pipeline_version"):
        if not isinstance(payload.get(field), str) or not payload[field].strip():
            errors.append(f"{field} must be a non-empty string.")

    if payload.get("analysis_mode") != "job_description":
        errors.append("analysis_mode must be 'job_description'.")

    if "job_description" in payload and not isinstance(payload["job_description"], str):
        errors.append("job_description must be a string when present.")
    return errors


def _validate_list_of_strings(payload: dict[str, Any], field: str) -> list[str]:
    value = payload.get(field)
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        return [f"{field} must be a list of strings."]
    return []


def _validate_jd_section(section: dict[str, Any]) -> list[str]:
    try:
        if validate_jd_output(section):
            return ["job_requirements does not match the expected job-description structure."]
    except Exception:
        return ["job_requirements could not be validated safely."]

    errors: list[str] = []
    for field in ("required_skills", "preferred_skills", "unclassified_skills"):
        if not isinstance(section.get(field), list):
            errors.append(f"job_requirements.{field} must be a list.")

    for field in ("experience_requirements", "education_requirements"):
        if not isinstance(section.get(field), dict):
            errors.append(f"job_requirements.{field} must be an object.")

    education = section.get("education_requirements")
    if isinstance(education, dict) and "fields_of_study" in education:
        if not isinstance(education["fields_of_study"], list):
            errors.append("job_requirements.education_requirements.fields_of_study must be a list.")

    if not isinstance(section.get("extraction_warnings"), list):
        errors.append("job_requirements.extraction_warnings must be a list.")
    return errors


def _validate_skill_gap_section(section: dict[str, Any]) -> list[str]:
    try:
        if validate_match_result(section):
            return ["skill_gap does not match the expected job-matching structure."]
    except Exception:
        return ["skill_gap could not be validated safely."]

    errors: list[str] = []
    for field in (
        "matched_skills",
        "partial_matches",
        "missing_required_skills",
        "missing_preferred_skills",
    ):
        if not isinstance(section.get(field), list):
            errors.append(f"skill_gap.{field} must be a list.")
    if not isinstance(section.get("matching_summary"), dict):
        errors.append("skill_gap.matching_summary must be an object.")
    if not isinstance(section.get("matching_warnings"), list):
        errors.append("skill_gap.matching_warnings must be a list.")
    return errors


def _validate_shap_factors(value: Any, field: str) -> list[str]:
    """Validate factor data accepted by RAG and emitted by the job pipeline."""
    if not isinstance(value, list):
        return [f"shap_explanation.{field} must be a list."]

    errors: list[str] = []
    for index, factor in enumerate(value):
        name: Any
        raw_value: Any

        # The current job pipeline emits dictionaries; context_builder also
        # accepts name/value pairs when converting factors into RAG context.
        if isinstance(factor, dict):
            name = factor.get("feature")
            raw_value = factor.get("shap_value")
        elif isinstance(factor, (list, tuple)) and len(factor) == 2:
            name, raw_value = factor
        else:
            errors.append(f"shap_explanation.{field}[{index}] has an invalid structure.")
            continue

        if not isinstance(name, str) or not name.strip():
            errors.append(f"shap_explanation.{field}[{index}] has an invalid factor name.")
            continue

        if isinstance(raw_value, bool):
            errors.append(f"shap_explanation.{field}[{index}] has an invalid factor value.")
            continue
        try:
            numeric_value = float(raw_value)
        except Exception:
            errors.append(f"shap_explanation.{field}[{index}] has an invalid factor value.")
            continue
        if not math.isfinite(numeric_value):
            errors.append(f"shap_explanation.{field}[{index}] has a non-finite factor value.")

    return errors


def validate_job_assessment_output(payload: Any) -> list[str]:
    """Return safe, non-sensitive validation errors for a job assessment result.

    Successful output and the pipeline's early error output have distinct shapes.
    Nullable readiness diagnostics and empty collections are accepted as emitted by
    the current pipeline.
    """
    if not isinstance(payload, dict):
        return ["Assessment output must be an object."]

    errors = _validate_common_fields(payload)
    status = payload.get("status")
    if not isinstance(status, str):
        return errors + ["status must be a string."]

    if status == ERROR_ASSESSMENT_STATUS:
        required = set(_ERROR_FIELDS) | {"schema_version", "pipeline_version", "analysis_mode", "status"}
        for field in sorted(required - payload.keys()):
            errors.append(f"Missing required error-output field: {field}.")
        for field, expected_type in _ERROR_FIELDS.items():
            if field in payload and not isinstance(payload[field], expected_type):
                errors.append(f"{field} has an invalid type for error output.")

        error_block = payload.get("error")
        if isinstance(error_block, dict):
            if not isinstance(error_block.get("error_code"), str):
                errors.append("error.error_code must be a string.")
            if not isinstance(error_block.get("message"), str):
                errors.append("error.message must be a string.")

        if isinstance(payload.get("job_requirements"), dict):
            errors.extend(_validate_jd_section(payload["job_requirements"]))
        for field in ("warnings", "limitations"):
            if isinstance(payload.get(field), list):
                errors.extend(_validate_list_of_strings(payload, field))
        return errors

    if status not in SUCCESSFUL_ASSESSMENT_STATUSES:
        return errors + ["status is not a recognised successful assessment status."]

    for field in sorted(set(_SUCCESS_FIELDS) - payload.keys()):
        errors.append(f"Missing required successful-output field: {field}.")

    for field, expected_type in _SUCCESS_FIELDS.items():
        if field in payload and not isinstance(payload[field], expected_type):
            errors.append(f"{field} has an invalid type.")

    for field in ("ood_diagnostics", "shap_explanation"):
        if field not in payload:
            errors.append(f"Missing required successful-output field: {field}.")
        elif payload[field] is not None and not isinstance(payload[field], dict):
            errors.append(f"{field} must be an object or null.")

    if isinstance(payload.get("job_requirements"), dict):
        errors.extend(_validate_jd_section(payload["job_requirements"]))
    if isinstance(payload.get("skill_gap"), dict):
        errors.extend(_validate_skill_gap_section(payload["skill_gap"]))

    readiness = payload.get("readiness_prediction")
    if isinstance(readiness, dict):
        probabilities = readiness.get("class_probabilities")
        if probabilities is not None and not isinstance(probabilities, dict):
            errors.append("readiness_prediction.class_probabilities must be an object.")
        reasons = readiness.get("abstention_reasons")
        if reasons is not None and not isinstance(reasons, list):
            errors.append("readiness_prediction.abstention_reasons must be a list.")

    ood = payload.get("ood_diagnostics")
    if isinstance(ood, dict) and "ood_reasons" in ood:
        if not isinstance(ood["ood_reasons"], list):
            errors.append("ood_diagnostics.ood_reasons must be a list.")

    shap = payload.get("shap_explanation")
    if isinstance(shap, dict):
        for field in ("top_positive_factors", "top_negative_factors"):
            if field in shap:
                errors.extend(_validate_shap_factors(shap[field], field))

    roadmap = payload.get("learning_roadmap")
    if isinstance(roadmap, dict) and "stages" in roadmap:
        stages = roadmap["stages"]
        if not isinstance(stages, list):
            errors.append("learning_roadmap.stages must be a list.")
        else:
            for stage in stages:
                if isinstance(stage, dict) and "learning_items" in stage:
                    if not isinstance(stage["learning_items"], list):
                        errors.append("learning_roadmap stage learning_items must be a list.")

    for field in ("warnings", "limitations"):
        if isinstance(payload.get(field), list):
            errors.extend(_validate_list_of_strings(payload, field))

    return errors
