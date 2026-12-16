"""Read-only assessment context extraction, intent routing, and query builder (Phase 15)."""

from __future__ import annotations

import re
from typing import Any

VALID_ASSISTANT_INTENTS: tuple[str, ...] = (
    "conversational_greeting",
    "roadmap_request",
    "project_recommendation",
    "interview_prep",
    "learning_resources",
    "shap_explanation",
    "readiness_explanation",
    "missing_skills",
    "compatibility_summary",
    "general_career",
)

_TECH_OR_CAREER_TERMS_RE = re.compile(
    r"\b(?:python|sql|docker|kubernetes|aws|azure|gcp|terraform|pandas|numpy|pytorch|"
    r"scikit|java|javascript|c\+\+|c#|pytest|playwright|owasp|roadmap|skills?|gaps?|"
    r"missing|readiness|shap|project|interview|resume|job|career|analyst|engineer|devops)\b",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"^(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|hi\s+there|hello\s+there)[!.,\s]*$",
    re.IGNORECASE,
)
_THANKS_RE = re.compile(r"^(?:thanks|thank\s+you|thx|appreciate\s+it)[!.,\s]*$", re.IGNORECASE)
_FAREWELL_RE = re.compile(r"^(?:bye|goodbye|see\s+you)[!.,\s]*$", re.IGNORECASE)
_CAPABILITIES_RE = re.compile(
    r"^(?:who\s+are\s+you|what\s+can\s+you\s+do|how\s+can\s+you\s+help|help)[?!.,\s]*$",
    re.IGNORECASE,
)


def classify_conversational_turn(question: str) -> str | None:
    """Conservatively detect greetings, thanks, farewells, or capability questions."""
    q = " ".join((question or "").strip().split())
    if not q or len(q.split()) > 6 or _TECH_OR_CAREER_TERMS_RE.search(q):
        return None
    if _GREETING_RE.match(q):
        return "greeting"
    if _THANKS_RE.match(q):
        return "thanks"
    if _FAREWELL_RE.match(q):
        return "farewell"
    if _CAPABILITIES_RE.match(q):
        return "capabilities"
    return None

_ROADMAP_RE = re.compile(
    r"\b(?:roadmap|learning\s+plan|study\s+plan|\d+[-\s]*(?:day|week|month)s?|"
    r"four[-\s]+week|eight[-\s]+week|hours?\s+(?:daily|per\s+day|a\s+day|weekly))\b",
    re.IGNORECASE,
)
_PROJECT_RE = re.compile(r"\b(?:projects?|portfolio|capstone|build\s+something)\b", re.IGNORECASE)
_INTERVIEW_RE = re.compile(r"\b(?:interview|interviews|interviewing|practice\s+questions?)\b", re.IGNORECASE)
_RESOURCE_RE = re.compile(
    r"\b(?:resources?|courses?|tutorials?|documentation|docs|where\s+(?:can|should)\s+i\s+learn|free)\b",
    re.IGNORECASE,
)
_SHAP_RE = re.compile(
    r"\b(?:shap|factors?|influenc(?:ing|ed)|feature\s+importance|why\s+did\s+i\s+(?:get|receive)\s+this)\b",
    re.IGNORECASE,
)
_READINESS_RE = re.compile(
    r"\b(?:readiness|ready|abstain|abstention|ood|out[-\s]of[-\s]distribution|"
    r"(?:readiness|model|my|this)\s+prediction|predicted\s+(?:class|readiness))\b",
    re.IGNORECASE,
)
_MISSING_RE = re.compile(
    r"\b(?:missing|skill\s+gaps?|gaps?|learn\s+first|learn\s+next|improve\s+my\s+skills?|"
    r"which\s+skills?|what\s+skills?\s+(?:am\s+i|do\s+i)|"
    r"(?:what|which\s+skills?)\s+should\s+i\s+(?:learn|study)\s+(?:next|first))\b",
    re.IGNORECASE,
)
_COMPAT_RE = re.compile(
    r"\b(?:compatibility|compatible|match|fit|summary|overview|how\s+did\s+i\s+do|coverage)\b",
    re.IGNORECASE,
)
_PERSONAL_CONTEXT_CUE_RE = re.compile(
    r"\b(?:my\s+(?:skills?|gaps?|missing|resume|profile|assessment|score|compatibility|readiness|job|role|target|interview)|"
    r"am\s+i|do\s+i\s+(?:have|need|miss)|based\s+on\s+my|for\s+this\s+(?:job|role)|"
    r"missing|skill\s+gaps?|this\s+job|that\s+job|this\s+role|that\s+role|target\s+(?:job|role)|"
    r"resume|assessment|compatibility|compatible)\b",
    re.IGNORECASE,
)


def _extract_skill_names(items: Any, key_candidates: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items or []:
        if isinstance(item, str):
            val = item.strip()
        elif isinstance(item, dict):
            val = ""
            for k in key_candidates:
                if item.get(k):
                    val = str(item[k]).strip()
                    break
        else:
            val = ""
        if val and val.casefold() not in seen:
            seen.add(val.casefold())
            out.append(val)
    return out


def extract_assessment_context(assessment: dict[str, Any] | None) -> dict[str, Any] | None:
    """Extract a sanitized, read-only summary from analyze_resume_for_job() output.

    Excludes candidate_id, names, emails, phones, addresses, and raw resume text.
    Preserves None values so missing evidence is never conflated with zero.
    """
    if not isinstance(assessment, dict) or not assessment:
        return None

    jd = assessment.get("job_requirements") or {}
    sg = assessment.get("skill_gap") or {}
    rp = assessment.get("readiness_prediction") or {}
    ood = assessment.get("ood_diagnostics") or {}
    shap = assessment.get("shap_explanation") or {}
    rm = assessment.get("learning_roadmap") or {}
    exp_req = jd.get("experience_requirements") or {}
    edu_req = jd.get("education_requirements") or {}

    job_title = jd.get("job_title") or sg.get("job_title") or rm.get("job_title")
    domain = jd.get("domain") or rm.get("domain")

    top_pos = [
        (str(f[0]), round(float(f[1]), 4))
        for f in (shap.get("top_positive_factors") or [])[:5]
        if isinstance(f, (list, tuple)) and len(f) >= 2
    ]
    top_neg = [
        (str(f[0]), round(float(f[1]), 4))
        for f in (shap.get("top_negative_factors") or [])[:5]
        if isinstance(f, (list, tuple)) and len(f) >= 2
    ]

    roadmap_stages = []
    for st in rm.get("stages") or []:
        if not isinstance(st, dict):
            continue
        roadmap_stages.append(
            {
                "stage_number": st.get("stage_number"),
                "title": st.get("title"),
                "skills": _extract_skill_names(st.get("learning_items"), ("skill_name", "skill")),
            }
        )

    return {
        "schema_version": assessment.get("schema_version"),
        "analysis_mode": assessment.get("analysis_mode"),
        "status": assessment.get("status"),
        "job_title": job_title,
        "domain": domain,
        "seniority": jd.get("seniority"),
        "required_skills": _extract_skill_names(jd.get("required_skills"), ("normalized_name", "original_mention")),
        "preferred_skills": _extract_skill_names(jd.get("preferred_skills"), ("normalized_name", "original_mention")),
        "matched_skills": _extract_skill_names(
            sg.get("matched_skills"), ("target_requirement", "requirement", "matched_skill", "candidate_skill")
        ),
        "partial_matches": _extract_skill_names(
            sg.get("partial_matches"), ("target_requirement", "requirement", "matched_skill", "candidate_skill")
        ),
        "missing_required_skills": _extract_skill_names(sg.get("missing_required_skills"), ("requirement",)),
        "missing_preferred_skills": _extract_skill_names(sg.get("missing_preferred_skills"), ("requirement",)),
        "required_coverage": sg.get("required_coverage"),
        "preferred_coverage": sg.get("preferred_coverage"),
        "overall_skill_compatibility": sg.get("overall_skill_compatibility"),
        "experience_requirements": {
            "min_years": exp_req.get("min_years"),
            "max_years": exp_req.get("max_years"),
        },
        "education_requirements": {
            "minimum_level": edu_req.get("minimum_level"),
            "fields_of_study": list(edu_req.get("fields_of_study") or []),
            "is_required": edu_req.get("is_required"),
        },
        "readiness_prediction": {
            "enabled": bool(rp.get("enabled", False)),
            "experimental": bool(rp.get("experimental", True)),
            "production_active": bool(rp.get("production_active", False)),
            "status": rp.get("status"),
            "should_abstain": bool(rp.get("should_abstain", False)),
            "abstention_reasons": list(rp.get("abstention_reasons") or []),
            "predicted_class": rp.get("predicted_class"),
            "class_probabilities": dict(rp.get("class_probabilities") or {}),
            "evidence_completeness": rp.get("evidence_completeness"),
            "probability_disclaimer": rp.get("probability_disclaimer"),
        },
        "ood_diagnostics": {
            "is_ood": ood.get("is_ood"),
            "evidence_completeness": ood.get("evidence_completeness"),
            "ood_reasons": list(ood.get("ood_reasons") or []),
        }
        if ood
        else None,
        "shap_explanation": {
            "human_readable_summary": shap.get("human_readable_summary"),
            "top_positive_factors": top_pos,
            "top_negative_factors": top_neg,
        }
        if shap
        else None,
        "learning_roadmap": {
            "total_stages": rm.get("total_stages"),
            "total_learning_items": rm.get("total_learning_items"),
            "stages": roadmap_stages,
        }
        if rm
        else None,
        "warnings": list(assessment.get("warnings") or []),
        "limitations": list(assessment.get("limitations") or []),
    }


def classify_intent(question: str, *, has_assessment: bool = False) -> str:
    """Deterministically route a user question to an assistant intent."""
    q = (question or "").strip()
    if not q:
        return "general_career"
    if _ROADMAP_RE.search(q):
        return "roadmap_request"
    if _PROJECT_RE.search(q):
        return "project_recommendation"
    if _INTERVIEW_RE.search(q):
        return "interview_prep"
    if _READINESS_RE.search(q) and has_assessment and not re.search(r"\b(?:shap|factors?|influenc)\b", q, re.IGNORECASE):
        return "readiness_explanation"
    if _SHAP_RE.search(q) and has_assessment:
        return "shap_explanation"
    if _READINESS_RE.search(q) and has_assessment:
        return "readiness_explanation"
    if _RESOURCE_RE.search(q):
        return "learning_resources"
    if _MISSING_RE.search(q) and has_assessment:
        return "missing_skills"
    if _COMPAT_RE.search(q) and has_assessment:
        return "compatibility_summary"
    return "general_career"


_DOMAIN_ALLOWED = {
    "software_development",
    "ai_ml",
    "data_science_analytics",
    "cloud_devops",
    "cybersecurity",
    "qa_testing",
}


def should_use_assessment_context(
    question: str,
    intent: str,
    *,
    is_followup: bool = False,
    prev_turn_used_assessment: bool = False,
    has_assessment: bool = False,
    ctx: dict[str, Any] | None = None,
) -> bool:
    """Decide whether a query should incorporate session assessment context.

    Prevents unrelated target-job/resume contamination on general technical questions
    (e.g., 'What is AI?', 'What is Docker?') while preserving personalization for
    gap/compatibility/roadmap queries and assessment follow-ups.
    """
    if not has_assessment:
        return False
    q = " ".join((question or "").strip().split())
    has_personal_cue = bool(_PERSONAL_CONTEXT_CUE_RE.search(q))

    if intent in ("compatibility_summary", "readiness_explanation", "shap_explanation", "roadmap_request"):
        return True
    if intent == "missing_skills":
        if is_followup and not has_personal_cue and not prev_turn_used_assessment:
            return False
        return True
    if intent == "general_career":
        if is_followup:
            return prev_turn_used_assessment or has_personal_cue
        return has_personal_cue

    # learning_resources, project_recommendation, interview_prep
    if is_followup:
        return prev_turn_used_assessment or has_personal_cue
    if has_personal_cue:
        return True
    # Generic requests without an outside topic ("Help me prepare for interviews.") personalize,
    # whereas an explicit outside technical topic without personal cues stays general.
    q_cf = q.casefold()
    if ctx:
        role = str(ctx.get("job_title") or "").strip().casefold()
        if role and role in q_cf:
            return True
        known_skills = {
            str(s).strip().casefold()
            for s in (
                (ctx.get("required_skills") or [])
                + (ctx.get("preferred_skills") or [])
                + (ctx.get("missing_required_skills") or [])
            )
            if str(s).strip()
        }
        if any(re.search(rf"(?<!\w){re.escape(sk)}(?!\w)", q_cf) for sk in known_skills):
            return True
    from AI.RAG.query_processor import process_query

    rec_skills = process_query(q, expand_esco=False).get("recognized_skills") or []
    return not bool(rec_skills)


def build_personalized_retrieval_query(
    question: str,
    ctx: dict[str, Any] | None,
    intent: str,
) -> tuple[str, dict[str, Any] | None]:
    """Construct a focused retrieval query and optional metadata filter from context."""
    q = " ".join((question or "").strip().split())
    if not ctx:
        filters: dict[str, Any] | None = None
        if intent == "project_recommendation":
            filters = {"source_type": "project_recommendation"}
        elif intent == "interview_prep":
            filters = {"source_type": "interview_prep"}
        elif intent == "learning_resources":
            filters = {"source_type": ["learning_resource", "official_documentation"]}
        return q, filters

    missing_req = list(ctx.get("missing_required_skills") or [])
    partial = list(ctx.get("partial_matches") or [])
    missing_pref = list(ctx.get("missing_preferred_skills") or [])
    focus_skills = (missing_req[:4] + partial[:2] + missing_pref[:2])[:5]
    role = str(ctx.get("job_title") or "").strip()
    domain = str(ctx.get("domain") or "").strip()

    filters_dict: dict[str, Any] = {}
    if domain in _DOMAIN_ALLOWED:
        filters_dict["domain"] = domain
    if intent == "project_recommendation":
        filters_dict["source_type"] = "project_recommendation"
    elif intent == "interview_prep":
        filters_dict["source_type"] = "interview_prep"
    elif intent == "learning_resources":
        filters_dict["source_type"] = ["learning_resource", "official_documentation", "skill_sequence"]
    elif intent == "roadmap_request":
        filters_dict["source_type"] = [
            "skill_sequence",
            "learning_resource",
            "official_documentation",
            "project_recommendation",
            "career_pathway",
        ]
    filters = filters_dict or None

    # Append focus skills if the user's question doesn't already name specific skills
    q_cf = q.casefold()
    extra_skills = [sk for sk in focus_skills if sk.casefold() not in q_cf]
    parts = [q]
    if role and role.casefold() not in q_cf and intent in (
        "roadmap_request",
        "project_recommendation",
        "interview_prep",
        "missing_skills",
    ):
        parts.append(role)
    if extra_skills:
        parts.append(" ".join(extra_skills[:4]))
    return " ".join(parts).strip(), filters


def format_assessment_context_block(ctx: dict[str, Any] | None, intent: str) -> str:
    """Format compact, sanitized assessment context relevant to the current intent."""
    if not ctx:
        return "(No candidate assessment provided.)"

    lines: list[str] = []
    if ctx.get("job_title"):
        lines.append(f"Target Role: {ctx['job_title']} (Domain: {ctx.get('domain') or 'unspecified'}, Seniority: {ctx.get('seniority') or 'unspecified'})")

    req_cov = ctx.get("required_coverage")
    pref_cov = ctx.get("preferred_coverage")
    overall = ctx.get("overall_skill_compatibility")
    lines.append(
        f"Skill Compatibility: required={req_cov if req_cov is not None else 'unavailable'}, "
        f"preferred={pref_cov if pref_cov is not None else 'unavailable'}, "
        f"overall={overall if overall is not None else 'unavailable'}"
    )
    if ctx.get("matched_skills"):
        lines.append(f"Matched Skills: {', '.join(ctx['matched_skills'][:12])}")
    if ctx.get("partial_matches"):
        lines.append(f"Partial Skill Matches: {', '.join(ctx['partial_matches'][:10])}")
    if ctx.get("missing_required_skills"):
        lines.append(f"Missing Required Skills: {', '.join(ctx['missing_required_skills'][:12])}")
    if ctx.get("missing_preferred_skills"):
        lines.append(f"Missing Preferred Skills: {', '.join(ctx['missing_preferred_skills'][:10])}")

    if intent in ("readiness_explanation", "shap_explanation", "compatibility_summary"):
        rp = ctx.get("readiness_prediction") or {}
        if not rp.get("enabled"):
            lines.append("Experimental Readiness: disabled by default in this assessment.")
        elif rp.get("should_abstain"):
            lines.append(
                f"Experimental Readiness: ABSTAINED (status={rp.get('status')}, reasons={rp.get('abstention_reasons')}). "
                "Do NOT treat abstained output as a reliable prediction."
            )
        else:
            lines.append(
                f"Experimental Readiness (uncalibrated, non-production): {rp.get('predicted_class')} "
                f"(status={rp.get('status')}, uncalibrated_scores={rp.get('class_probabilities')})"
            )
        ood = ctx.get("ood_diagnostics")
        if ood:
            lines.append(
                f"OOD Diagnostics: is_ood={ood.get('is_ood')}, completeness={ood.get('evidence_completeness')}, reasons={ood.get('ood_reasons')}"
            )
        shap = ctx.get("shap_explanation")
        if shap and intent == "shap_explanation":
            lines.append(f"SHAP Summary: {shap.get('human_readable_summary')}")
            lines.append(f"SHAP Top Positive: {shap.get('top_positive_factors')}")
            lines.append(f"SHAP Top Negative: {shap.get('top_negative_factors')}")

    if ctx.get("warnings"):
        lines.append(f"Assessment Warnings: {ctx['warnings'][:3]}")

    return "\n".join(lines)
