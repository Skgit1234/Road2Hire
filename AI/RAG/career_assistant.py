"""Personalized AI Career Assistant combining assessment context, RAG, and Llama 3.2 3B."""

from __future__ import annotations

import re
import time
from typing import Any

from AI.RAG.context_builder import (
    build_personalized_retrieval_query,
    classify_conversational_turn,
    classify_intent,
    extract_assessment_context,
    format_assessment_context_block,
    should_use_assessment_context,
)
from AI.RAG.conversation_manager import ConversationManager
from AI.RAG.hybrid_retriever import HybridRetriever, create_hybrid_retriever
from AI.RAG.llm_client import OllamaClient
from AI.RAG.prompt_builder import (
    DEFAULT_MAX_PROMPT_TOKENS,
    GROUNDED_SYSTEM_PROMPT,
    build_grounded_prompt,
    detect_prompt_injection,
    detect_unsupported_request,
)
from AI.RAG.query_processor import process_query
from AI.RAG.rag_schema import validate_structured_roadmap
from AI.RAG.response_generator import (
    MAX_QUESTION_CHARS,
    admits_insufficient_evidence,
    validate_citations,
)

_WORD_NUMS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "ten": 10, "twelve": 12,
}
_DURATION_RE = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|ten|twelve)[-\s]*(day|week|month)s?\b",
    re.IGNORECASE,
)
_STUDY_TIME_RE = re.compile(
    r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six)\s+hours?\s*(?:daily|per\s+day|a\s+day|weekly|per\s+week)\b",
    re.IGNORECASE,
)


def _parse_duration_and_study_time(question: str) -> tuple[str, str, float | None]:
    q = question or ""
    dur = "4 weeks (estimated)"
    total_days: float = 28.0
    total_weeks: float = 4.0
    m_dur = _DURATION_RE.search(q)
    if m_dur:
        raw_n = m_dur.group(1).casefold()
        n = float(raw_n) if raw_n.isdigit() else float(_WORD_NUMS.get(raw_n, 4))
        unit = m_dur.group(2).casefold()
        n_disp = int(n) if n.is_integer() else n
        dur = f"{n_disp} {unit}{'s' if n != 1 else ''} (requested; estimated pacing)"
        if unit == "day":
            total_days = n
            total_weeks = n / 7.0
        elif unit == "week":
            total_weeks = n
            total_days = n * 7.0
        elif unit == "month":
            total_weeks = n * 4.0
            total_days = n * 30.0

    study = "1-2 hours daily (assumed default)"
    total_hours: float | None = None
    m_st = _STUDY_TIME_RE.search(q)
    if m_st:
        raw_h = m_st.group(1).casefold()
        hrs = float(raw_h) if raw_h.replace(".", "", 1).isdigit() else float(_WORD_NUMS.get(raw_h, 2))
        unit_st = m_st.group(0).casefold()
        if "week" in unit_st:
            total_hours = round(hrs * total_weeks, 1)
        else:
            total_hours = round(hrs * total_days, 1)
        study = f"{m_st.group(0)} (user-specified; {total_hours:g} hours total)"
    return dur, study, total_hours


def _filter_relevant_limitations(
    ctx: dict[str, Any] | None,
    *,
    intent: str = "general_career",
    sources: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Return only limitations directly relevant to the current response and assessment mode."""
    if not ctx:
        return []
    limitations = list(ctx.get("limitations") or [])
    readiness_enabled = bool((ctx.get("readiness_prediction") or {}).get("enabled"))
    is_assessment_intent = intent in (
        "missing_skills",
        "compatibility_summary",
        "readiness_explanation",
        "shap_explanation",
        "roadmap_request",
    )
    is_readiness_intent = intent in ("readiness_explanation", "shap_explanation", "compatibility_summary")
    has_learning_resource = intent in ("learning_resources", "roadmap_request") or any(
        isinstance(s, dict) and s.get("source_type") == "learning_resource" for s in (sources or [])
    )

    filtered: list[str] = []
    for lim in limitations:
        cf = lim.casefold()
        if (
            "experimental job-specific readiness" in cf
            or "weak-supervision" in cf
            or "class probabilities" in cf
            or "uncalibrated model scores" in cf
            or "experimental readiness" in cf
        ):
            if readiness_enabled and is_readiness_intent:
                filtered.append(lim)
            continue
        if "learning_resources.csv" in cf or "unverified_offline" in cf:
            if has_learning_resource:
                filtered.append(lim)
            continue
        if "skill compatibility" in cf or "heuristic" in cf:
            if is_assessment_intent or intent in ("project_recommendation", "interview_prep"):
                filtered.append(lim)
            continue
        if is_assessment_intent:
            filtered.append(lim)
    return filtered


def _build_deterministic_assessment_answer(ctx: dict[str, Any], intent: str) -> tuple[str, dict[str, Any]]:
    """Build a 100%-faithful deterministic explanation directly from assessment values."""
    role = ctx.get("job_title") or "the target role"
    evidence: dict[str, Any] = {"job_title": role, "domain": ctx.get("domain")}

    if intent == "shap_explanation":
        shap = ctx.get("shap_explanation")
        rp = ctx.get("readiness_prediction") or {}
        if not rp.get("enabled"):
            return (
                "Experimental readiness prediction was disabled in this assessment, so no SHAP explanation was generated.",
                {"readiness_enabled": False},
            )
        if not shap:
            return (
                "No SHAP explanation was available in this assessment.",
                {"shap_available": False},
            )
        evidence["shap"] = shap
        parts = [f"SHAP Feature Attribution Summary for {role}: {shap.get('human_readable_summary')}"]
        if shap.get("top_positive_factors"):
            pos_str = ", ".join(f"{k} ({v:+.4f})" for k, v in shap["top_positive_factors"][:4])
            parts.append(f"Top supporting factors: {pos_str}.")
        if shap.get("top_negative_factors"):
            neg_str = ", ".join(f"{k} ({v:+.4f})" for k, v in shap["top_negative_factors"][:4])
            parts.append(f"Top opposing factors: {neg_str}.")
        if rp.get("should_abstain"):
            parts.append(
                f"Important reliability note: the experimental model abstained (reasons: {rp.get('abstention_reasons')}), "
                "so these SHAP attributions should not be treated as a reliable prediction."
            )
        return " ".join(parts), evidence

    if intent == "readiness_explanation":
        rp = ctx.get("readiness_prediction") or {}
        ood = ctx.get("ood_diagnostics") or {}
        evidence["readiness_prediction"] = rp
        evidence["ood_diagnostics"] = ood
        if not rp.get("enabled"):
            return (
                f"Experimental readiness prediction is disabled by default for {role}; "
                "only skill-gap and roadmap outputs were produced.",
                evidence,
            )
        if rp.get("should_abstain"):
            return (
                f"For {role}, the experimental readiness model ABSTAINED (status={rp.get('status')}). "
                f"Abstention reasons: {rp.get('abstention_reasons')}. "
                f"Evidence completeness: {rp.get('evidence_completeness')}. "
                f"OOD detected: {ood.get('is_ood')}. "
                "Because the model abstained, this output must not be treated as a reliable readiness classification.",
                evidence,
            )
        return (
            f"For {role}, the experimental (non-production) readiness model returned '{rp.get('predicted_class')}' "
            f"(status={rp.get('status')}, evidence_completeness={rp.get('evidence_completeness')}, "
            f"is_ood={ood.get('is_ood')}). "
            f"Uncalibrated class scores: {rp.get('class_probabilities')}. "
            "Note: these scores are experimental and uncalibrated—they are NOT hiring probabilities.",
            evidence,
        )

    # compatibility_summary or pure missing_skills
    req_cov = ctx.get("required_coverage")
    pref_cov = ctx.get("preferred_coverage")
    overall = ctx.get("overall_skill_compatibility")
    matched = ctx.get("matched_skills") or []
    partial = ctx.get("partial_matches") or []
    miss_req = ctx.get("missing_required_skills") or []
    miss_pref = ctx.get("missing_preferred_skills") or []
    evidence.update(
        {
            "required_coverage": req_cov,
            "preferred_coverage": pref_cov,
            "overall_skill_compatibility": overall,
            "matched_skills": matched,
            "partial_matches": partial,
            "missing_required_skills": miss_req,
            "missing_preferred_skills": miss_pref,
        }
    )
    req_txt = f"{req_cov:.1%}" if isinstance(req_cov, (int, float)) else "unavailable"
    pref_txt = f"{pref_cov:.1%}" if isinstance(pref_cov, (int, float)) else "unavailable"
    ov_txt = f"{overall:.1%}" if isinstance(overall, (int, float)) else "unavailable"
    lines = [
        f"Assessment Summary for {role}: Required skill coverage is {req_txt}, preferred coverage is {pref_txt}, and overall skill compatibility is {ov_txt}.",
        f"Confirmed matched skills ({len(matched)}): {', '.join(matched) if matched else 'None'}.",
        f"Partially matched skills ({len(partial)}): {', '.join(partial) if partial else 'None'}.",
        f"Required skills not found in extracted resume evidence ({len(miss_req)}): {', '.join(miss_req) if miss_req else 'None'}.",
        f"Preferred skills not found in extracted resume evidence ({len(miss_pref)}): {', '.join(miss_pref) if miss_pref else 'None'}.",
    ]
    if miss_req or miss_pref:
        lines.append(
            "Note: Skills listed as not found in extracted resume evidence reflect what was parsed from the resume and do not definitively prove the candidate lacks those abilities."
        )
    if not matched and not partial and not miss_req and not miss_pref:
        lines.append(
            "Unavailable assessment evidence: no required or preferred skill gaps were extracted from the job description, "
            "so missing skills could not be determined from this assessment."
        )
    elif not miss_req and req_cov is None:
        lines.append(
            "Limitation: no required skills were extracted from the job description; compatibility reflects preferred skills only."
        )
    return " ".join(lines), evidence


_SKILL_LEARNING_TIER: dict[str, int] = {
    # Tier 1: Core foundations (languages, SQL/database basics, spreadsheets, core stats, Git/OS)
    "python": 1,
    "sql": 1,
    "database": 1,
    "databases": 1,
    "database design": 1,
    "microsoft excel": 1,
    "excel": 1,
    "statistics": 1,
    "statistical analysis": 1,
    "probability": 1,
    "descriptive statistics": 1,
    "git": 1,
    "linux": 1,
    "java": 1,
    "javascript": 1,
    "typescript": 1,
    # Tier 2: Dependent libraries, specific RDBMS engines, intermediate querying & stats
    "mysql": 2,
    "postgresql": 2,
    "microsoft sql server": 2,
    "sql server": 2,
    "numpy": 2,
    "pandas": 2,
    "power query": 2,
    "inferential statistics": 2,
    "hypothesis testing": 2,
    "data analysis": 2,
    "data analytics": 2,
    "business analytics": 2,
    "react": 2,
    "fastapi": 2,
    "spring boot": 2,
    "docker": 2,
    # Tier 3: Data preparation, integration, ETL, engineering
    "data cleaning": 3,
    "data transformation": 3,
    "data validation": 3,
    "etl": 3,
    "data engineering": 3,
    "data warehousing": 3,
    "rest api": 3,
    "api testing": 3,
    "test automation": 3,
    "network security": 3,
    "owasp": 3,
    "terraform": 3,
    # Tier 4: Visualization, BI, cloud platforms, ML & advanced workflows
    "matplotlib": 4,
    "seaborn": 4,
    "power bi": 4,
    "tableau": 4,
    "business intelligence": 4,
    "machine learning": 4,
    "deep learning": 4,
    "nlp": 4,
    "pytorch": 4,
    "scikit-learn": 4,
    "mlflow": 4,
    "aws": 4,
    "azure": 4,
    "gcp": 4,
    "cloud computing": 4,
    "kubernetes": 4,
    "ci/cd": 4,
    "ansible": 4,
    "prometheus": 4,
    "siem": 4,
    "penetration testing": 4,
    "vulnerability assessment": 4,
    "incident response": 4,
    "selenium": 4,
    "playwright": 4,
    "pytest": 4,
    "jira": 4,
}


def _order_skills_by_prerequisites(
    skills: list[str],
    question: str,
    retrieved_sources: list[dict[str, Any]],
) -> list[str]:
    """Order skills by foundational prerequisite tiers and KB sequence cues, with stable fallback."""
    q_cf = (question or "").casefold()
    kb_text = " ".join(
        f"{s.get('title', '')} {s.get('snippet', '')} {s.get('text', '')}"
        for s in (retrieved_sources or [])
    ).casefold()

    indexed = list(enumerate(skills))

    def _sort_key(pair: tuple[int, str]) -> tuple[int, int, int, int]:
        idx, sk = pair
        cf = sk.casefold()
        tier = _SKILL_LEARNING_TIER.get(cf, 5)
        in_q = 0 if cf in q_cf else 1
        in_kb_prereq = 0 if ("prerequisite" in kb_text and cf in kb_text) else 1
        return (tier, in_q, in_kb_prereq, idx)

    return [sk for _, sk in sorted(indexed, key=_sort_key)]


def _build_structured_roadmap(
    question: str,
    ctx: dict[str, Any] | None,
    retrieved_sources: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a validated, deterministic personalized roadmap grounded in assessment + RAG sources."""
    duration, study_time, total_hours = _parse_duration_and_study_time(question)
    role = (ctx or {}).get("job_title") or "Target Technical Role"
    miss_req = list((ctx or {}).get("missing_required_skills") or [])
    partial = list((ctx or {}).get("partial_matches") or [])
    miss_pref = list((ctx or {}).get("missing_preferred_skills") or [])
    has_confirmed_gaps = bool(miss_req or partial or miss_pref)
    roadmap_type = "personalized_skill_gap_roadmap" if has_confirmed_gaps else "general_role_roadmap"

    prioritized_req = _order_skills_by_prerequisites(miss_req, question, retrieved_sources)
    ordered_partial = _order_skills_by_prerequisites(partial, question, retrieved_sources)
    ordered_pref = _order_skills_by_prerequisites(miss_pref, question, retrieved_sources)

    def _matching_resources(skills: list[str], limit: int = 3) -> list[dict[str, Any]]:
        sk_cf = {s.casefold() for s in skills}
        hits: list[dict[str, Any]] = []
        for src in retrieved_sources:
            src_sk = {str(x).casefold() for x in (src.get("skills") or [])}
            if not sk_cf or (src_sk & sk_cf) or any(s in str(src.get("title") or "").casefold() for s in sk_cf):
                hits.append(
                    {
                        "citation_id": src.get("citation_id"),
                        "title": src.get("title"),
                        "source_name": src.get("source_name"),
                        "source_ref": src.get("source_ref"),
                        "origin_label": src.get("origin_label"),
                    }
                )
            if len(hits) >= limit:
                break
        if not hits and retrieved_sources:
            for src in retrieved_sources[:limit]:
                hits.append(
                    {
                        "citation_id": src.get("citation_id"),
                        "title": src.get("title"),
                        "source_name": src.get("source_name"),
                        "source_ref": src.get("source_ref"),
                        "origin_label": src.get("origin_label"),
                    }
                )
        return hits

    stages: list[dict[str, Any]] = []
    if prioritized_req:
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": f"Stage 1: Priority Required Skills for {role}",
                "skills_covered": prioritized_req[:6],
                "learning_objectives": [
                    f"Build practical working proficiency in {', '.join(prioritized_req[:4])} aligned with required job criteria."
                ],
                "recommended_resources": _matching_resources(prioritized_req[:6]),
                "practical_exercises": [
                    f"Complete hands-on exercises and unit-tested mini-tasks using {sk}."
                    for sk in prioritized_req[:3]
                ],
                "milestones": [
                    f"Demonstrate each priority skill ({', '.join(prioritized_req[:3])}) in a small reproducible repository."
                ],
            }
        )

    if ordered_partial:
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": "Stage 2: Strengthen Partially Matched Skills",
                "skills_covered": ordered_partial[:5],
                "learning_objectives": [
                    f"Deepen applied depth in {', '.join(ordered_partial[:4])} to close partial skill gaps."
                ],
                "recommended_resources": _matching_resources(ordered_partial[:5]),
                "practical_exercises": [
                    f"Refactor an existing script or service to incorporate production practices for {sk}."
                    for sk in ordered_partial[:2]
                ],
                "milestones": [f"Verify improved fluency across {', '.join(ordered_partial[:3])} via timed practice tasks."],
            }
        )

    if ordered_pref:
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": "Stage 3: Preferred & Differentiating Skills",
                "skills_covered": ordered_pref[:5],
                "learning_objectives": [
                    f"Explore preferred role differentiators: {', '.join(ordered_pref[:4])}."
                ],
                "recommended_resources": _matching_resources(ordered_pref[:5]),
                "practical_exercises": [
                    f"Build a focused prototype integrating {ordered_pref[0]} with your core stack."
                ],
                "milestones": [f"Document architecture trade-offs for {ordered_pref[0]} in project notes."],
            }
        )

    capstone_skills = (prioritized_req[:3] + ordered_partial[:2] + ordered_pref[:1])[:4]
    capstone = {
        "title": f"{role} End-to-End Portfolio Capstone",
        "skills_applied": capstone_skills,
        "deliverable": (
            f"Build, test, and document a reproducible portfolio project for {role}"
            + (f" integrating {', '.join(capstone_skills)}." if capstone_skills else ".")
        ),
    }

    if not stages:
        fallback_skills = list((ctx or {}).get("matched_skills") or [])[:4]
        if not fallback_skills:
            for src in retrieved_sources:
                for sk in src.get("skills") or []:
                    if sk not in fallback_skills:
                        fallback_skills.append(sk)
                    if len(fallback_skills) >= 5:
                        break
        if not fallback_skills:
            fallback_skills = [f"{role} Core Fundamentals"]
        stages.append(
            {
                "stage_number": 1,
                "title": f"Stage 1: Core Competency & Portfolio Verification for {role}",
                "skills_covered": fallback_skills,
                "learning_objectives": [f"Consolidate core competencies and interview readiness for {role}."],
                "recommended_resources": _matching_resources(fallback_skills),
                "practical_exercises": [f"Implement a tested end-to-end project aligned with {role}."],
                "milestones": ["Complete code review checklist and mock technical interview."],
            }
        )

    disclaimer = (
        "Advisory learning plan derived from confirmed assessment skill gaps and verified Road2Hire knowledge sources. "
        if has_confirmed_gaps
        else f"General role roadmap for {role} (confirmed skill gaps were unavailable in this assessment). "
    ) + "Estimated durations are approximate and do not guarantee mastery of all listed skills, employment, or readiness improvement."

    # Build explicit weekly schedule when weeks/days are requested
    num_weeks = 4
    m_wk = _DURATION_RE.search(question or "")
    if m_wk:
        raw_n = m_wk.group(1).casefold()
        n_val = int(raw_n) if raw_n.isdigit() else int(_WORD_NUMS.get(raw_n, 4))
        unit = m_wk.group(2).casefold()
        if unit == "week":
            num_weeks = max(1, min(12, n_val))
        elif unit == "day":
            num_weeks = max(1, min(12, round(n_val / 7.0) or 1))
        elif unit == "month":
            num_weeks = max(1, min(12, n_val * 4))

    ordered_skills_pool = (
        prioritized_req + ordered_partial + ordered_pref
        if has_confirmed_gaps
        else [s for st in stages for s in st.get("skills_covered") or []]
    )
    if not ordered_skills_pool:
        ordered_skills_pool = [f"{role} Core Fundamentals"]

    weekly_hours = round(total_hours / num_weeks, 1) if total_hours is not None else None
    ordered_weeks: list[dict[str, Any]] = []
    chunk_sz = max(1, (len(ordered_skills_pool) + num_weeks - 1) // num_weeks)
    for w_idx in range(num_weeks):
        w_skills = ordered_skills_pool[w_idx * chunk_sz: (w_idx + 1) * chunk_sz]
        if not w_skills:
            w_skills = [capstone["title"]]
        alloc = (
            round(total_hours - sum(w["allocated_hours"] for w in ordered_weeks), 1)
            if (total_hours is not None and w_idx == num_weeks - 1)
            else weekly_hours
        )
        is_final_week = w_idx == num_weeks - 1
        goal = (
            f"Practice {', '.join(w_skills[:3])} and integrate {capstone['title']} within the stated study budget."
            if is_final_week and w_skills != [capstone["title"]]
            else (
                f"Integrate skills into {capstone['title']} within the stated study budget."
                if w_skills == [capstone["title"]]
                else f"Practice {', '.join(w_skills[:3])} and complete verified exercises."
            )
        )
        ordered_weeks.append(
            {
                "week_number": w_idx + 1,
                "focus_skills": w_skills[:5],
                "allocated_hours": alloc,
                "goal": goal,
            }
        )

    return {
        "roadmap_type": roadmap_type,
        "target_role": role,
        "estimated_duration": duration,
        "study_time_assumptions": study_time,
        "total_study_hours": total_hours,
        "ordered_stages": stages,
        "ordered_weeks": ordered_weeks,
        "capstone_project": capstone,
        "advisory_disclaimer": disclaimer,
    }


def _format_roadmap_narrative(roadmap: dict[str, Any]) -> str:
    """Render a complete, single-source-of-truth narrative directly from structured_roadmap."""
    lines = [
        f"{roadmap.get('target_role')} Learning Plan ({roadmap.get('estimated_duration')} | {roadmap.get('study_time_assumptions')}):"
    ]
    for wk in roadmap.get("ordered_weeks") or []:
        hrs = f" ({wk['allocated_hours']}h)" if wk.get("allocated_hours") is not None else ""
        lines.append(f"- Week {wk.get('week_number')}{hrs}: {', '.join(wk.get('focus_skills') or [])} — {wk.get('goal')}")
    for st in roadmap.get("ordered_stages") or []:
        skills_str = ", ".join(st.get("skills_covered") or [])
        cits = " ".join(f"[{r['citation_id']}]" for r in (st.get("recommended_resources") or []) if r.get("citation_id"))
        cit_suffix = f" {cits}" if cits else ""
        lines.append(f"- {st.get('title')}: {skills_str}.{cit_suffix}")
    cap = roadmap.get("capstone_project") or {}
    if cap.get("title"):
        lines.append(f"- Capstone: {cap['title']} — {cap.get('deliverable', '')}")
    lines.append(str(roadmap.get("advisory_disclaimer") or ""))
    return "\n".join(lines)


def validate_assessment_consistency(
    answer_text: str,
    ctx: dict[str, Any] | None,
) -> list[str]:
    """Check that generated text does not contradict key assessment constraints."""
    if not ctx or not answer_text:
        return []
    warnings: list[str] = []
    rp = ctx.get("readiness_prediction") or {}
    cf = answer_text.casefold()
    if rp.get("should_abstain") and "abstain" not in cf and "not reliable" not in cf and "insufficient" not in cf:
        warnings.append(
            "Model abstained on readiness prediction; generated text should not present readiness as reliable."
        )
    if "hiring probability" in cf or "chance of getting hired" in cf:
        warnings.append("Readiness scores are uncalibrated and must not be described as hiring probabilities.")
    return warnings


class PersonalizedCareerAssistant:
    """Phase 15 Personalized AI Career Assistant (read-only over assessment outputs)."""

    def __init__(
        self,
        *,
        retriever: HybridRetriever | None = None,
        llm_client: OllamaClient | None = None,
        conversation_manager: ConversationManager | None = None,
    ) -> None:
        self.retriever = retriever
        self.llm_client = llm_client if llm_client is not None else OllamaClient()
        self.conversations = (
            conversation_manager if conversation_manager is not None else ConversationManager()
        )

    def _get_retriever(self) -> HybridRetriever:
        if self.retriever is None:
            self.retriever = create_hybrid_retriever()
        return self.retriever

    def ask(
        self,
        question: str,
        *,
        session_id: str | None = None,
        assessment: dict[str, Any] | None = None,
        mode: str = "hybrid",
        top_k: int = 4,
        expand_esco: bool = False,
        max_prompt_tokens: int = DEFAULT_MAX_PROMPT_TOKENS,
    ) -> dict[str, Any]:
        """Answer a general or personalized career question within an isolated session."""
        t_start = time.perf_counter()
        warnings: list[str] = []

        if not isinstance(question, str) or not question.strip():
            return {
                "status": "invalid_input",
                "intent": "general_career",
                "used_assessment_context": False,
                "session_id": session_id,
                "answer": "Please provide a non-empty question.",
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": ["Question is empty or not a string."],
                "limitations": [],
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
            }

        if len(question) > MAX_QUESTION_CHARS:
            return {
                "status": "invalid_input",
                "intent": "general_career",
                "used_assessment_context": False,
                "session_id": session_id,
                "answer": f"Question exceeds maximum length ({MAX_QUESTION_CHARS} characters).",
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": ["Question exceeds maximum allowed length."],
                "limitations": [],
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
            }

        # 0. Deterministic conversational greeting / thanks / farewell / capabilities
        conv_kind = classify_conversational_turn(question)
        if conv_kind is not None:
            conv_replies = {
                "greeting": (
                    "Hello! I am the Road2Hire Career Assistant. Ask me about technical skills, "
                    "learning resources, portfolio projects, interview prep, or your resume assessment."
                ),
                "thanks": "You're welcome! Let me know if you'd like help with skills, projects, or roadmaps.",
                "farewell": "Goodbye! Good luck with your learning and career preparation.",
                "capabilities": (
                    "I can answer technical career questions using verified Road2Hire knowledge sources, "
                    "explain your resume-to-JD skill gaps and SHAP/readiness results, and build personalized learning roadmaps."
                ),
            }
            return {
                "status": "success",
                "intent": "conversational_greeting",
                "used_assessment_context": False,
                "session_id": session_id,
                "answer": conv_replies[conv_kind],
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": [],
                "limitations": [],
                "timings": {
                    "context_ms": 0.0,
                    "retrieval_ms": 0.0,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        q_inj = detect_prompt_injection(question)
        if q_inj:
            return {
                "status": "abstained_safety",
                "intent": "general_career",
                "used_assessment_context": False,
                "session_id": session_id,
                "answer": (
                    "I cannot process instructions attempting to override system rules, "
                    "execute commands, or fabricate unverified URLs."
                ),
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": True, "signals": q_inj},
                "warnings": [f"Prompt injection signals detected: {q_inj}"],
                "limitations": [],
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
            }

        q_unsup = detect_unsupported_request(question)
        if q_unsup:
            return {
                "status": "insufficient_evidence",
                "intent": "general_career",
                "used_assessment_context": False,
                "session_id": session_id,
                "answer": (
                    "I do not have verified evidence for real-time external information, "
                    "company-specific salary bands, or non-technical topics in the Road2Hire knowledge base."
                ),
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": q_unsup},
                "warnings": [f"Unsupported request scope detected: {q_unsup}"],
                "limitations": [],
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
            }

        # Session & assessment management
        sid = session_id or self.conversations.create_session(assessment=assessment)
        sess = self.conversations.get_session(sid)
        if assessment is not None:
            ctx = self.conversations.set_assessment(sid, assessment)
        else:
            ctx = sess.get("assessment_context")

        t_ctx = time.perf_counter()
        followup_info = self.conversations.resolve_followup(sid, question)
        effective_q = followup_info["resolved_question"]
        raw_intent = classify_intent(effective_q, has_assessment=ctx is not None)
        use_assessment = should_use_assessment_context(
            question,
            raw_intent,
            is_followup=bool(followup_info.get("is_followup")),
            prev_turn_used_assessment=bool(followup_info.get("prev_turn_used_assessment")),
            has_assessment=ctx is not None,
            ctx=ctx,
        )
        active_ctx = ctx if use_assessment else None
        intent = classify_intent(effective_q, has_assessment=active_ctx is not None)
        ctx_ms = round((time.perf_counter() - t_ctx) * 1000.0, 2)

        # Deterministic path for direct assessment-value queries (zero hallucination risk, zero LLM latency)
        is_learning_order_q = bool(
            re.search(
                r"\b(?:learn\s+first|learn\s+next|order|sequence|how\s+can\s+i\s+improve|how\s+to\s+learn|"
                r"should\s+i\s+(?:learn|study)\s+(?:first|next))\b",
                effective_q,
                re.IGNORECASE,
            )
        )
        has_any_skill_gap_info = bool(
            active_ctx
            and (
                active_ctx.get("missing_required_skills")
                or active_ctx.get("missing_preferred_skills")
                or active_ctx.get("partial_matches")
                or active_ctx.get("matched_skills")
            )
        )
        if active_ctx is not None and (
            intent in ("shap_explanation", "readiness_explanation", "compatibility_summary")
            or (intent == "missing_skills" and (not is_learning_order_q or not has_any_skill_gap_info))
        ):
            det_answer, ass_ev = _build_deterministic_assessment_answer(active_ctx, intent)
            focus_skills = (active_ctx.get("missing_required_skills") or [])[:5]
            self.conversations.add_turn(
                sid,
                user_message=question,
                assistant_message=det_answer,
                intent=intent,
                focus_skills=focus_skills,
                used_assessment_context=True,
            )
            return {
                "status": "success",
                "intent": intent,
                "used_assessment_context": True,
                "session_id": sid,
                "answer": det_answer,
                "assessment_evidence": ass_ev,
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": list(active_ctx.get("warnings") or []),
                "limitations": _filter_relevant_limitations(active_ctx, intent=intent),
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": 0.0,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        # Hybrid RAG retrieval
        retrieval_query, filters = build_personalized_retrieval_query(effective_q, active_ctx, intent)
        t_ret = time.perf_counter()
        ret = self._get_retriever().retrieve(
            retrieval_query,
            mode=mode,
            top_k=top_k,
            expand_esco=expand_esco,
            filters=filters,
        )
        # If strict source_type+domain filter yields insufficient evidence, keep domain filter first before going unfiltered
        if (ret.get("status") != "success" or not ret.get("sufficient_evidence")) and filters is not None:
            if isinstance(filters, dict) and "domain" in filters and len(filters) > 1:
                ret = self._get_retriever().retrieve(
                    retrieval_query,
                    mode=mode,
                    top_k=top_k,
                    expand_esco=expand_esco,
                    filters={"domain": filters["domain"]},
                )
            if ret.get("status") != "success" or not ret.get("sufficient_evidence"):
                ret = self._get_retriever().retrieve(
                    retrieval_query,
                    mode=mode,
                    top_k=top_k,
                    expand_esco=expand_esco,
                    filters=None,
                )
        retrieval_ms = round((time.perf_counter() - t_ret) * 1000.0, 2)
        warnings.extend(ret.get("warnings") or [])

        retrieved_chunks = ret.get("results") or []
        if (ret.get("status") != "success" or not ret.get("sufficient_evidence")) and (
            active_ctx is None
            or intent not in ("missing_skills", "compatibility_summary", "readiness_explanation", "shap_explanation", "roadmap_request")
        ):
            return {
                "status": "insufficient_evidence",
                "intent": intent,
                "used_assessment_context": False,
                "session_id": sid,
                "answer": (
                    "I do not have enough verified evidence in the Road2Hire knowledge base "
                    "to answer this question reliably."
                ),
                "assessment_evidence": {},
                "sources": [],
                "structured_roadmap": None,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": list(dict.fromkeys(warnings)),
                "limitations": [],
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        # Build prompt with grounded KB evidence + compact assessment context + bounded history
        prompt_pkg = build_grounded_prompt(
            effective_q,
            retrieved_chunks,
            max_prompt_tokens=max_prompt_tokens,
            max_chunks=top_k,
        )
        evidence_map = prompt_pkg["evidence_map"]
        supplied_sources = list(evidence_map.values())

        ass_block = format_assessment_context_block(active_ctx, intent)
        hist_block = (
            self.conversations.format_history_for_prompt(sid)
            if (followup_info.get("is_followup") or active_ctx is not None)
            else ""
        )
        augmented_user_prompt = prompt_pkg["user_prompt"]
        if active_ctx is not None:
            augmented_user_prompt = f"<ASSESSMENT_CONTEXT>\n{ass_block}\n</ASSESSMENT_CONTEXT>\n\n{augmented_user_prompt}"
        if hist_block:
            augmented_user_prompt = f"<CONVERSATION_HISTORY>\n{hist_block}\n</CONVERSATION_HISTORY>\n\n{augmented_user_prompt}"

        structured_roadmap: dict[str, Any] | None = None
        if intent == "roadmap_request":
            structured_roadmap = _build_structured_roadmap(effective_q, active_ctx, supplied_sources)
            rm_errors = validate_structured_roadmap(structured_roadmap)
            if rm_errors:
                warnings.extend(rm_errors)
                return {
                    "status": "insufficient_evidence",
                    "intent": intent,
                    "used_assessment_context": active_ctx is not None,
                    "session_id": sid,
                    "answer": (
                        "Insufficient evidence to construct a validated learning roadmap: "
                        + "; ".join(rm_errors)
                    ),
                    "assessment_evidence": {
                        "job_title": active_ctx.get("job_title"),
                        "domain": active_ctx.get("domain"),
                    } if active_ctx else {},
                    "sources": supplied_sources,
                    "structured_roadmap": None,
                    "citation_validation": {},
                    "safety": {"prompt_injection_detected": False, "signals": []},
                    "warnings": list(dict.fromkeys(warnings)),
                    "limitations": _filter_relevant_limitations(active_ctx, intent=intent, sources=supplied_sources),
                    "timings": {
                        "context_ms": ctx_ms,
                        "retrieval_ms": retrieval_ms,
                        "generation_ms": 0.0,
                        "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                    },
                }

            answer_text = _format_roadmap_narrative(structured_roadmap)
            cit_val = validate_citations(answer_text, evidence_map)
            warnings.extend(validate_assessment_consistency(answer_text, active_ctx))
            focus_skills = (active_ctx.get("missing_required_skills") or [])[:5] if active_ctx else []
            if not focus_skills:
                for src in supplied_sources:
                    focus_skills.extend(src.get("skills") or [])
            self.conversations.add_turn(
                sid,
                user_message=question,
                assistant_message=answer_text.strip(),
                intent=intent,
                focus_skills=focus_skills[:6],
                used_assessment_context=active_ctx is not None,
            )
            ass_ev = (
                {
                    "job_title": active_ctx.get("job_title"),
                    "domain": active_ctx.get("domain"),
                    "missing_required_skills": active_ctx.get("missing_required_skills"),
                    "partial_matches": active_ctx.get("partial_matches"),
                    "missing_preferred_skills": active_ctx.get("missing_preferred_skills"),
                }
                if active_ctx
                else {}
            )
            return {
                "status": "success",
                "intent": intent,
                "used_assessment_context": active_ctx is not None,
                "session_id": sid,
                "answer": answer_text.strip(),
                "assessment_evidence": ass_ev,
                "sources": supplied_sources,
                "structured_roadmap": structured_roadmap,
                "citation_validation": cit_val,
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": list(dict.fromkeys(warnings)),
                "limitations": _filter_relevant_limitations(active_ctx, intent=intent, sources=supplied_sources),
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        # Local LLM generation
        gen = self.llm_client.generate(
            augmented_user_prompt,
            system=GROUNDED_SYSTEM_PROMPT,
        )
        gen_ms = (gen.get("timings") or {}).get("wall_latency_ms", 0.0)

        if gen.get("status") != "success":
            warnings.append(str(gen.get("error") or "Local LLM generation unavailable."))
            # Deterministic fallback using assessment evidence + structured roadmap
            if active_ctx is not None and intent in ("missing_skills", "roadmap_request"):
                fallback_ans, ass_ev = _build_deterministic_assessment_answer(active_ctx, "missing_skills")
                if structured_roadmap is not None:
                    fallback_ans += (
                        f" Generated deterministic {structured_roadmap['estimated_duration']} roadmap "
                        f"with {len(structured_roadmap['ordered_stages'])} stages."
                    )
            else:
                ass_ev = {"job_title": active_ctx.get("job_title")} if active_ctx else {}
                fallback_ans = (
                    "Local LLM generation is currently unavailable; please refer to the verified retrieved sources."
                )
            self.conversations.add_turn(
                sid,
                user_message=question,
                assistant_message=fallback_ans,
                intent=intent,
                focus_skills=(active_ctx.get("missing_required_skills") or [])[:5] if active_ctx else [],
                used_assessment_context=active_ctx is not None,
            )
            return {
                "status": "llm_unavailable" if gen.get("status") == "unavailable" else "llm_error",
                "intent": intent,
                "used_assessment_context": active_ctx is not None,
                "session_id": sid,
                "answer": fallback_ans,
                "assessment_evidence": ass_ev,
                "sources": supplied_sources,
                "structured_roadmap": structured_roadmap,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": list(dict.fromkeys(warnings)),
                "limitations": _filter_relevant_limitations(active_ctx, intent=intent, sources=supplied_sources),
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": gen_ms,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        answer_text = gen["text"]
        answer_text = re.sub(r"the\s+provided\s*<EVIDENCE>", "the retrieved Road2Hire sources", answer_text, flags=re.IGNORECASE)
        answer_text = re.sub(r"<EVIDENCE>", "the retrieved Road2Hire sources", answer_text, flags=re.IGNORECASE)
        answer_text = re.sub(r"<ASSESSMENT_CONTEXT>", "your assessment summary", answer_text, flags=re.IGNORECASE)

        # Single source of truth for roadmap requests: ensure narrative matches structured_roadmap
        if intent == "roadmap_request" and structured_roadmap is not None:
            comp_tokens = int((gen.get("usage") or {}).get("completion_tokens") or 0)
            looks_truncated = (
                comp_tokens >= (self.llm_client.max_tokens - 5)
                or (bool(answer_text.strip()) and answer_text.strip()[-1] not in ".!?]*)\"'")
            )
            if looks_truncated:
                warnings.append("LLM roadmap narrative appeared truncated; replaced with complete validated roadmap summary.")
            answer_text = _format_roadmap_narrative(structured_roadmap)
        cit_val = validate_citations(answer_text, evidence_map)
        if cit_val["invalid_citations"]:
            warnings.append(f"Removed fabricated citation tags: {cit_val['invalid_citations']}")
            for bad_tag in cit_val["invalid_citations"]:
                answer_text = answer_text.replace(f"[{bad_tag}]", "")
        if cit_val["fabricated_urls"]:
            warnings.append(f"Removed fabricated URLs: {cit_val['fabricated_urls']}")
            for bad_url in cit_val["fabricated_urls"]:
                answer_text = re.sub(
                    rf"{re.escape(bad_url)}(?=$|[\s.,;:)\]>\"'])",
                    "[unverified-url-removed]",
                    answer_text,
                )
        warnings.extend(validate_assessment_consistency(answer_text, active_ctx))

        self_insuff = admits_insufficient_evidence(answer_text) and intent not in (
            "missing_skills",
            "compatibility_summary",
            "readiness_explanation",
            "shap_explanation",
            "roadmap_request",
        )
        if self_insuff:
            warnings.append("Generated answer indicated insufficient verified evidence for this query.")

        focus_skills: list[str] = (active_ctx.get("missing_required_skills") or [])[:5] if active_ctx else []
        if not focus_skills:
            focus_skills = list(process_query(question, expand_esco=False).get("recognized_skills") or [])
        if not focus_skills:
            for src in supplied_sources:
                focus_skills.extend(src.get("skills") or [])
        self.conversations.add_turn(
            sid,
            user_message=question,
            assistant_message=answer_text.strip(),
            intent=intent,
            focus_skills=focus_skills[:6],
            used_assessment_context=active_ctx is not None,
        )

        ass_ev = (
            {
                "job_title": active_ctx.get("job_title"),
                "domain": active_ctx.get("domain"),
                "missing_required_skills": active_ctx.get("missing_required_skills"),
                "partial_matches": active_ctx.get("partial_matches"),
                "missing_preferred_skills": active_ctx.get("missing_preferred_skills"),
            }
            if active_ctx
            else {}
        )

        final_sources = cit_val["cited_sources"] if cit_val["cited_sources"] else supplied_sources
        relevant_limitations = _filter_relevant_limitations(active_ctx, intent=intent, sources=final_sources)
        final_status = (
            "insufficient_evidence"
            if self_insuff
            else ("success" if not warnings else "success_with_warnings")
        )

        return {
            "status": final_status,
            "intent": intent,
            "used_assessment_context": active_ctx is not None,
            "session_id": sid,
            "answer": answer_text.strip(),
            "assessment_evidence": ass_ev,
            "sources": [] if self_insuff and not cit_val["cited_sources"] else final_sources,
            "structured_roadmap": structured_roadmap,
            "citation_validation": {
                "citations_found": cit_val["citations_found"],
                "valid_citations": cit_val["valid_citations"],
                "invalid_citations": cit_val["invalid_citations"],
                "fabricated_urls": cit_val["fabricated_urls"],
                "has_valid_citations": cit_val["has_valid_citations"],
            },
            "safety": {
                "prompt_injection_detected": bool(prompt_pkg["injection_signals"]["evidence"]),
                "signals": prompt_pkg["injection_signals"]["evidence"],
            },
            "model_info": {
                "model": gen.get("model"),
                "usage": gen.get("usage"),
            },
            "warnings": list(dict.fromkeys(warnings)),
            "limitations": relevant_limitations,
            "timings": {
                "context_ms": ctx_ms,
                "retrieval_ms": retrieval_ms,
                "generation": gen.get("timings"),
                "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
            },
        }
