"""Personalized AI Career Assistant combining assessment context, RAG, and Llama 3.2 3B."""

from __future__ import annotations

import re
import time
from typing import Any

from AI.RAG.context_builder import (
    build_personalized_retrieval_query,
    classify_intent,
    extract_assessment_context,
    format_assessment_context_block,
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
from AI.RAG.response_generator import MAX_QUESTION_CHARS, validate_citations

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


def _parse_duration_and_study_time(question: str) -> tuple[str, str]:
    q = question or ""
    dur = "4 weeks (estimated)"
    m_dur = _DURATION_RE.search(q)
    if m_dur:
        raw_n = m_dur.group(1).casefold()
        n = int(raw_n) if raw_n.isdigit() else _WORD_NUMS.get(raw_n, 4)
        unit = m_dur.group(2).casefold()
        dur = f"{n} {unit}{'s' if n != 1 else ''} (requested; estimated pacing)"

    study = "1-2 hours daily (assumed default)"
    m_st = _STUDY_TIME_RE.search(q)
    if m_st:
        study = f"{m_st.group(0)} (user-specified)"
    return dur, study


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
        f"Matched skills ({len(matched)}): {', '.join(matched) if matched else 'None'}.",
        f"Partial matches ({len(partial)}): {', '.join(partial) if partial else 'None'}.",
        f"Missing required skills ({len(miss_req)}): {', '.join(miss_req) if miss_req else 'None'}.",
        f"Missing preferred skills ({len(miss_pref)}): {', '.join(miss_pref) if miss_pref else 'None'}.",
    ]
    return " ".join(lines), evidence


def _build_structured_roadmap(
    question: str,
    ctx: dict[str, Any] | None,
    retrieved_sources: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a validated, deterministic personalized roadmap grounded in assessment + RAG sources."""
    duration, study_time = _parse_duration_and_study_time(question)
    role = (ctx or {}).get("job_title") or "Target Technical Role"
    miss_req = list((ctx or {}).get("missing_required_skills") or [])
    partial = list((ctx or {}).get("partial_matches") or [])
    miss_pref = list((ctx or {}).get("missing_preferred_skills") or [])

    # Check if user asked to focus on a specific skill mentioned in retrieved sources or question
    q_cf = (question or "").casefold()
    prioritized_req = sorted(miss_req, key=lambda s: (0 if s.casefold() in q_cf else 1, s.casefold()))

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

    if partial:
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": "Stage 2: Strengthen Partially Matched Skills",
                "skills_covered": partial[:5],
                "learning_objectives": [
                    f"Deepen applied depth in {', '.join(partial[:4])} to close partial skill gaps."
                ],
                "recommended_resources": _matching_resources(partial[:5]),
                "practical_exercises": [
                    f"Refactor an existing script or service to incorporate production practices for {sk}."
                    for sk in partial[:2]
                ],
                "milestones": [f"Verify improved fluency across {', '.join(partial[:3])} via timed practice tasks."],
            }
        )

    if miss_pref:
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": "Stage 3: Preferred & Differentiating Skills",
                "skills_covered": miss_pref[:5],
                "learning_objectives": [
                    f"Explore preferred role differentiators: {', '.join(miss_pref[:4])}."
                ],
                "recommended_resources": _matching_resources(miss_pref[:5]),
                "practical_exercises": [
                    f"Build a focused prototype integrating {miss_pref[0]} with your core stack."
                ],
                "milestones": [f"Document architecture trade-offs for {miss_pref[0]} in project notes."],
            }
        )

    capstone_skills = (prioritized_req[:3] + partial[:2] + miss_pref[:1])[:4]
    capstone = {
        "title": f"{role} End-to-End Portfolio Capstone",
        "skills_applied": capstone_skills,
        "deliverable": (
            f"Build, test, and document a reproducible portfolio project for {role}"
            + (f" integrating {', '.join(capstone_skills)}." if capstone_skills else ".")
        ),
    }

    if not stages:
        stages.append(
            {
                "stage_number": 1,
                "title": f"Stage 1: Core Competency & Portfolio Verification for {role}",
                "skills_covered": list((ctx or {}).get("matched_skills") or [])[:4],
                "learning_objectives": [f"Consolidate core competencies and interview readiness for {role}."],
                "recommended_resources": _matching_resources([]),
                "practical_exercises": [f"Implement a tested end-to-end project aligned with {role}."],
                "milestones": ["Complete code review checklist and mock technical interview."],
            }
        )

    return {
        "target_role": role,
        "estimated_duration": duration,
        "study_time_assumptions": study_time,
        "ordered_stages": stages,
        "capstone_project": capstone,
        "advisory_disclaimer": (
            "Advisory learning plan derived from assessment skill gaps and verified Road2Hire knowledge sources. "
            "Estimated durations are approximate and do not guarantee mastery, employment, or readiness improvement."
        ),
    }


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
        intent = classify_intent(effective_q, has_assessment=ctx is not None)
        ctx_ms = round((time.perf_counter() - t_ctx) * 1000.0, 2)

        # Deterministic path for direct assessment-value queries (zero hallucination risk, zero LLM latency)
        if ctx is not None and intent in (
            "shap_explanation",
            "readiness_explanation",
            "compatibility_summary",
        ):
            det_answer, ass_ev = _build_deterministic_assessment_answer(ctx, intent)
            focus_skills = (ctx.get("missing_required_skills") or [])[:5]
            self.conversations.add_turn(
                sid,
                user_message=question,
                assistant_message=det_answer,
                intent=intent,
                focus_skills=focus_skills,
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
                "warnings": list(ctx.get("warnings") or []),
                "limitations": list(ctx.get("limitations") or []),
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": 0.0,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        # Hybrid RAG retrieval
        retrieval_query, filters = build_personalized_retrieval_query(effective_q, ctx, intent)
        t_ret = time.perf_counter()
        ret = self._get_retriever().retrieve(
            retrieval_query,
            mode=mode,
            top_k=top_k,
            expand_esco=expand_esco,
            filters=filters,
        )
        # If strict source_type filter yields insufficient evidence, retry unfiltered once
        if (ret.get("status") != "success" or not ret.get("sufficient_evidence")) and filters is not None:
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
        if (ret.get("status") != "success" or not ret.get("sufficient_evidence")) and ctx is None:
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

        ass_block = format_assessment_context_block(ctx, intent)
        hist_block = self.conversations.format_history_for_prompt(sid)
        augmented_user_prompt = prompt_pkg["user_prompt"]
        if ctx is not None:
            augmented_user_prompt = f"<ASSESSMENT_CONTEXT>\n{ass_block}\n</ASSESSMENT_CONTEXT>\n\n{augmented_user_prompt}"
        if hist_block:
            augmented_user_prompt = f"<CONVERSATION_HISTORY>\n{hist_block}\n</CONVERSATION_HISTORY>\n\n{augmented_user_prompt}"

        structured_roadmap: dict[str, Any] | None = None
        if intent == "roadmap_request":
            structured_roadmap = _build_structured_roadmap(effective_q, ctx, supplied_sources)

        # Local LLM generation
        gen = self.llm_client.generate(
            augmented_user_prompt,
            system=GROUNDED_SYSTEM_PROMPT,
        )
        gen_ms = (gen.get("timings") or {}).get("wall_latency_ms", 0.0)

        if gen.get("status") != "success":
            warnings.append(str(gen.get("error") or "Local LLM generation unavailable."))
            # Deterministic fallback using assessment evidence + structured roadmap
            if ctx is not None and intent in ("missing_skills", "roadmap_request"):
                fallback_ans, ass_ev = _build_deterministic_assessment_answer(ctx, "missing_skills")
                if structured_roadmap is not None:
                    fallback_ans += (
                        f" Generated deterministic {structured_roadmap['estimated_duration']} roadmap "
                        f"with {len(structured_roadmap['ordered_stages'])} stages."
                    )
            else:
                ass_ev = {"job_title": ctx.get("job_title")} if ctx else {}
                fallback_ans = (
                    "Local LLM generation is currently unavailable; please refer to the verified retrieved sources."
                )
            self.conversations.add_turn(
                sid,
                user_message=question,
                assistant_message=fallback_ans,
                intent=intent,
                focus_skills=(ctx.get("missing_required_skills") or [])[:5] if ctx else [],
            )
            return {
                "status": "llm_unavailable" if gen.get("status") == "unavailable" else "llm_error",
                "intent": intent,
                "used_assessment_context": ctx is not None,
                "session_id": sid,
                "answer": fallback_ans,
                "assessment_evidence": ass_ev,
                "sources": supplied_sources,
                "structured_roadmap": structured_roadmap,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "warnings": list(dict.fromkeys(warnings)),
                "limitations": list(ctx.get("limitations") or []) if ctx else [],
                "timings": {
                    "context_ms": ctx_ms,
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": gen_ms,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
            }

        answer_text = gen["text"]
        cit_val = validate_citations(answer_text, evidence_map)
        if cit_val["invalid_citations"]:
            warnings.append(f"Removed fabricated citation tags: {cit_val['invalid_citations']}")
            for bad_tag in cit_val["invalid_citations"]:
                answer_text = answer_text.replace(f"[{bad_tag}]", "")
        if cit_val["fabricated_urls"]:
            warnings.append(f"Removed fabricated URLs: {cit_val['fabricated_urls']}")
            for bad_url in cit_val["fabricated_urls"]:
                answer_text = answer_text.replace(bad_url, "[unverified-url-removed]")
        warnings.extend(validate_assessment_consistency(answer_text, ctx))

        focus_skills = (ctx.get("missing_required_skills") or [])[:5] if ctx else []
        if not focus_skills:
            for src in supplied_sources:
                focus_skills.extend(src.get("skills") or [])
        self.conversations.add_turn(
            sid,
            user_message=question,
            assistant_message=answer_text.strip(),
            intent=intent,
            focus_skills=focus_skills[:6],
        )

        ass_ev = (
            {
                "job_title": ctx.get("job_title"),
                "domain": ctx.get("domain"),
                "missing_required_skills": ctx.get("missing_required_skills"),
                "partial_matches": ctx.get("partial_matches"),
                "missing_preferred_skills": ctx.get("missing_preferred_skills"),
            }
            if ctx
            else {}
        )

        return {
            "status": "success" if not warnings else "success_with_warnings",
            "intent": intent,
            "used_assessment_context": ctx is not None,
            "session_id": sid,
            "answer": answer_text.strip(),
            "assessment_evidence": ass_ev,
            "sources": cit_val["cited_sources"] if cit_val["cited_sources"] else supplied_sources,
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
            "limitations": list(ctx.get("limitations") or []) if ctx else [],
            "timings": {
                "context_ms": ctx_ms,
                "retrieval_ms": retrieval_ms,
                "generation": gen.get("timings"),
                "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
            },
        }
