"""Deterministic job-specific feature extraction for Phase 5."""

from __future__ import annotations

import re
from typing import Any

from AI.Feature_Engineering.feature_schema import (
    JOB_FEATURE_SCHEMA_VERSION,
    JOB_READINESS_FEATURE_NAMES,
    V2_CORE_FEATURE_NAMES,
    V2_CORE_SCHEMA_VERSION,
)
from AI.Job_Description_Processing.requirement_extractor import _classify_domain_text
from AI.Job_Matching.hybrid_jd_matcher import _extract_candidate_skills

_EDU_ORDINAL = {
    "Associate": 1,
    "Bachelor's": 2,
    "Master's": 3,
    "PhD": 4,
}

_SENIORITY_ORDINAL = {
    "entry": 1,
    "junior": 2,
    "mid": 3,
    "senior": 4,
    "lead": 5,
}

_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_DATE_ENDPOINT_RE = re.compile(
    r"(?:(?P<mon>[A-Za-z]{3,9})\s+)?(?P<yr>(?:19|20)\d{2})"
    r"|(?P<num_mon>0?[1-9]|1[0-2])[/.-](?P<num_yr>(?:19|20)\d{2})"
    r"|(?P<present>\bpresent\b|\bcurrent\b|\bnow\b)",
    re.IGNORECASE,
)


def _parse_endpoint(text: str, *, is_end: bool, reference_year: int) -> int | None:
    m = _DATE_ENDPOINT_RE.search(text.strip())
    if not m:
        return None
    if m.group("present"):
        return reference_year * 12 + 12
    if m.group("num_yr"):
        yr = int(m.group("num_yr"))
        mo = int(m.group("num_mon"))
        return yr * 12 + mo
    yr = int(m.group("yr"))
    mon_str = (m.group("mon") or "").casefold()
    if mon_str in _MONTH_MAP:
        mo = _MONTH_MAP[mon_str]
    else:
        mo = 12 if is_end else 1
    return yr * 12 + mo


def compute_non_overlapping_experience_years(
    candidate_profile: dict[str, Any],
    *,
    reference_year: int = 2026,
) -> float | None:
    """Compute total years of experience without double-counting overlapping intervals.

    Returns ``None`` when no reliable experience evidence exists (never fabricates 0.0).
    """
    explicit = candidate_profile.get("experience_duration_years")
    if isinstance(explicit, (int, float)) and not isinstance(explicit, bool) and explicit >= 0.0:
        return round(float(explicit), 2)

    exp_list = candidate_profile.get("work_experience") or candidate_profile.get("experience") or []
    if not isinstance(exp_list, list):
        return None

    intervals: list[tuple[int, int]] = []
    for entry in exp_list:
        if not isinstance(entry, dict):
            continue
        raw_dates = str(entry.get("dates") or "").strip()
        if not raw_dates:
            continue
        parts = re.split(r"\s*(?:-|–|—|\bto\b)\s*", raw_dates, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            continue
        start_m = _parse_endpoint(parts[0], is_end=False, reference_year=reference_year)
        end_m = _parse_endpoint(parts[1], is_end=True, reference_year=reference_year)
        if start_m is not None and end_m is not None and end_m >= start_m:
            intervals.append((start_m, end_m))

    if not intervals:
        return None

    intervals.sort()
    merged: list[list[int]] = [[intervals[0][0], intervals[0][1]]]
    for s, e in intervals[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    total_months = sum(max(1, e - s) for s, e in merged)
    return round(total_months / 12.0, 2)


def _normalize_education_level(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    t = raw.casefold()
    if any(k in t for k in ("phd", "ph.d", "doctorate")):
        return "PhD"
    if any(k in t for k in ("master", "m.s.", "m.sc", "m.tech", "mba", "msc")):
        return "Master's"
    if any(k in t for k in ("bachelor", "b.s.", "b.sc", "b.tech", "b.e.", "bsc", "undergraduate")):
        return "Bachelor's"
    if any(k in t for k in ("associate", "diploma")):
        return "Associate"
    return None


def _candidate_education_level(candidate_profile: dict[str, Any]) -> str | None:
    best_lvl: str | None = None
    best_ord = 0

    def _consider(raw: Any) -> None:
        nonlocal best_lvl, best_ord
        lvl = _normalize_education_level(str(raw) if raw is not None else None)
        if lvl and _EDU_ORDINAL[lvl] > best_ord:
            best_ord = _EDU_ORDINAL[lvl]
            best_lvl = lvl

    _consider(candidate_profile.get("education_level"))
    for ed in candidate_profile.get("education") or []:
        if isinstance(ed, dict):
            _consider(ed.get("degree"))
        elif isinstance(ed, str):
            _consider(ed)
    return best_lvl


def _candidate_domain(candidate_profile: dict[str, Any]) -> str:
    explicit = str(candidate_profile.get("domain") or "").strip().casefold()
    if explicit and explicit != "other":
        return explicit
    roles = list(candidate_profile.get("previous_roles") or [])
    for exp in candidate_profile.get("work_experience") or candidate_profile.get("experience") or []:
        if isinstance(exp, dict) and exp.get("title"):
            roles.append(str(exp["title"]))
    if roles:
        dom = _classify_domain_text(" ".join(roles).casefold())
        if dom != "other":
            return dom
    return "other"


def extract_job_readiness_features(
    candidate_profile: dict[str, Any],
    job_requirements: dict[str, Any],
    matching_result: dict[str, Any],
    *,
    reference_year: int = 2026,
) -> dict[str, Any]:
    """Extract deterministic, leakage-free numerical features for Phase 7 readiness modeling."""
    warnings: list[str] = []

    cand_skills = _extract_candidate_skills(candidate_profile if isinstance(candidate_profile, dict) else {})
    total_cand_skills = len(cand_skills)

    req_cov = matching_result.get("required_coverage")
    pref_cov = matching_result.get("preferred_coverage")
    overall_compat = matching_result.get("overall_skill_compatibility")

    matched = list(matching_result.get("matched_skills") or [])
    partial = list(matching_result.get("partial_matches") or [])
    all_matches = matched + partial
    summary = matching_result.get("matching_summary") or {}
    tier_breakdown = summary.get("tier_breakdown") or {}

    sem_sims = [
        float(m["semantic_similarity"])
        for m in all_matches
        if m.get("matching_tier") == "semantic" and m.get("semantic_similarity") is not None
    ]
    semantic_similarity_score = round(sum(sem_sims) / len(sem_sims), 4) if sem_sims else 0.0

    graph_credits = [
        float(m["assigned_credit"])
        for m in all_matches
        if m.get("matching_tier") == "graph" and m.get("assigned_credit") is not None
    ]
    graph_proximity_score = round(sum(graph_credits) / len(graph_credits), 4) if graph_credits else 0.0

    missing_req = int(summary.get("missing_required_count", len(matching_result.get("missing_required_skills") or [])))
    missing_pref = int(summary.get("missing_preferred_count", len(matching_result.get("missing_preferred_skills") or [])))

    alt_results = list(matching_result.get("alternative_group_results") or [])
    alt_ratio = (
        round(sum(1 for g in alt_results if g.get("satisfied")) / len(alt_results), 4)
        if alt_results
        else None
    )

    # Experience alignment
    exp_years = compute_non_overlapping_experience_years(candidate_profile, reference_year=reference_year)
    jd_exp = job_requirements.get("experience_requirements") or {}
    if jd_exp.get("negated_mentions"):
        jd_min_exp: float | None = 0.0
    else:
        jd_min_exp = jd_exp.get("min_years")

    if exp_years is not None and jd_min_exp is not None:
        exp_gap: float | None = round(float(exp_years) - float(jd_min_exp), 2)
    else:
        exp_gap = None
        if exp_years is None:
            warnings.append("Candidate experience years unavailable; experience_years and experience_gap left null.")

    # Skill-specific experience alignment
    skill_spec = jd_exp.get("skill_specific") or []
    if skill_spec and exp_years is not None:
        cand_names_cf = {s["name"].casefold() for s in cand_skills}
        met = sum(
            1 for item in skill_spec
            if str(item.get("skill") or "").casefold() in cand_names_cf
            and float(exp_years) >= float(item.get("min_years") or 0.0)
        )
        skill_spec_ratio: float | None = round(met / len(skill_spec), 4)
    else:
        skill_spec_ratio = None

    # Education alignment
    jd_edu = job_requirements.get("education_requirements") or {}
    req_edu_lvl = jd_edu.get("minimum_level")
    if jd_edu.get("is_required") is False or not req_edu_lvl or req_edu_lvl not in _EDU_ORDINAL:
        edu_match: float | None = None
    else:
        cand_edu_lvl = _candidate_education_level(candidate_profile)
        if cand_edu_lvl is None:
            edu_match = None
            warnings.append("Candidate education level unavailable; education_match left null.")
        else:
            diff = _EDU_ORDINAL[cand_edu_lvl] - _EDU_ORDINAL[req_edu_lvl]
            edu_match = 1.0 if diff >= 0 else (0.5 if diff == -1 else 0.0)

    # Seniority alignment (check explicit candidate seniority, then explicit title keywords)
    cand_sen = str(candidate_profile.get("seniority") or "").strip().casefold()
    if cand_sen not in _SENIORITY_ORDINAL:
        title_blob = " ".join(
            [str(r) for r in (candidate_profile.get("previous_roles") or [])]
            + [
                str(e.get("title") or "")
                for e in (candidate_profile.get("work_experience") or candidate_profile.get("experience") or [])
                if isinstance(e, dict)
            ]
        ).casefold()
        for lvl, kws in (
            ("lead", ("lead", "principal", "staff", "architect")),
            ("senior", ("senior", "sr.", "sr ")),
            ("mid", ("mid-level", "mid level", "intermediate")),
            ("junior", ("junior", "jr.", "jr ")),
            ("entry", ("entry-level", "entry level", "intern", "graduate", "fresher")),
        ):
            if any(k in title_blob for k in kws):
                cand_sen = lvl
                break
    jd_sen = str(job_requirements.get("seniority") or "").strip().casefold()
    if cand_sen in _SENIORITY_ORDINAL and jd_sen in _SENIORITY_ORDINAL:
        s_diff = _SENIORITY_ORDINAL[cand_sen] - _SENIORITY_ORDINAL[jd_sen]
        sen_match: float | None = 1.0 if s_diff >= 0 else (0.5 if s_diff == -1 else 0.0)
    else:
        sen_match = None

    # Domain alignment
    cand_dom = _candidate_domain(candidate_profile)
    jd_dom = str(job_requirements.get("domain") or "other").strip().casefold()
    domain_match = 1 if (cand_dom != "other" and jd_dom != "other" and cand_dom == jd_dom) else 0

    # Certification alignment
    jd_certs = list(job_requirements.get("certifications") or [])
    if not jd_certs:
        cert_match: float | None = None
    elif "certifications" not in candidate_profile:
        cert_match = None
        warnings.append("Candidate certifications field missing; certification_match left null.")
    else:
        cand_certs_blob = " ".join(str(c) for c in (candidate_profile.get("certifications") or [])).casefold()
        matched_certs = sum(
            1 for jc in jd_certs if str(jc.get("name") or "").casefold() in cand_certs_blob
        )
        cert_match = round(matched_certs / len(jd_certs), 4)

    # ood_distance_feature remains null in the 20-feature schema; Phase 9 OOD detection
    # runs separately via JobSpecificOODDetector (reported under `ood_diagnostics`).
    ood_distance: float | None = None

    features: dict[str, float | int | None] = {
        "essential_skill_coverage": round(float(req_cov), 4) if req_cov is not None else None,
        "optional_skill_coverage": round(float(pref_cov), 4) if pref_cov is not None else None,
        "semantic_similarity_score": semantic_similarity_score,
        "graph_proximity_score": graph_proximity_score,
        "missing_essential_count": missing_req,
        "missing_optional_count": missing_pref,
        "total_candidate_skills": total_cand_skills,
        "experience_years": exp_years,
        "experience_gap": exp_gap,
        "education_match": edu_match,
        "seniority_match": sen_match,
        "domain_match": domain_match,
        "ood_distance_feature": ood_distance,
        "overall_skill_compatibility": round(float(overall_compat), 4) if overall_compat is not None else None,
        "certification_match": cert_match,
        "skill_specific_experience_met": skill_spec_ratio,
        "alternative_group_satisfied_ratio": alt_ratio,
        "exact_match_count": int(tier_breakdown.get("exact", sum(1 for m in all_matches if m.get("matching_tier") == "exact"))),
        "graph_match_count": int(tier_breakdown.get("graph", sum(1 for m in all_matches if m.get("matching_tier") == "graph"))),
        "semantic_match_count": int(tier_breakdown.get("semantic", sum(1 for m in all_matches if m.get("matching_tier") == "semantic"))),
    }

    ordered_vector = [features[name] for name in JOB_READINESS_FEATURE_NAMES]
    v2_core_vector = [features[name] for name in V2_CORE_FEATURE_NAMES]

    return {
        "schema_version": JOB_FEATURE_SCHEMA_VERSION,
        "v2_core_schema_version": V2_CORE_SCHEMA_VERSION,
        "metadata": {
            "candidate_id": candidate_profile.get("candidate_id"),
            "job_id": job_requirements.get("job_id") or matching_result.get("job_id"),
        },
        "feature_names": list(JOB_READINESS_FEATURE_NAMES),
        "features": features,
        "feature_vector": ordered_vector,
        "v2_core_feature_names": list(V2_CORE_FEATURE_NAMES),
        "v2_core_feature_vector": v2_core_vector,
        "missing_feature_flags": {name: (features[name] is None) for name in JOB_READINESS_FEATURE_NAMES},
        "extraction_warnings": warnings,
    }
