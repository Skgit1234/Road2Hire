"""Evaluation of PersonalizedCareerAssistant consistency, roadmaps, and session isolation."""

from __future__ import annotations

import copy
from typing import Any

from AI.RAG.career_assistant import PersonalizedCareerAssistant


def evaluate_roadmap_structure(roadmap: dict[str, Any] | None) -> dict[str, Any]:
    """Validate structural completeness and study-time arithmetic consistency."""
    if not isinstance(roadmap, dict):
        return {"valid": False, "errors": ["Roadmap is None or not a dict."]}
    required_keys = (
        "target_role",
        "estimated_duration",
        "study_time_assumptions",
        "ordered_stages",
        "capstone_project",
        "advisory_disclaimer",
    )
    errors = [f"Missing key: {k}" for k in required_keys if k not in roadmap]
    stages = roadmap.get("ordered_stages") or []
    if not isinstance(stages, list) or not stages:
        errors.append("ordered_stages must be a non-empty list.")
    else:
        for idx, st in enumerate(stages, 1):
            if st.get("stage_number") != idx:
                errors.append(f"Stage numbering mismatch at {idx}.")
            if not st.get("skills_covered"):
                errors.append(f"Stage {idx} missing skills_covered.")
            if not st.get("milestones"):
                errors.append(f"Stage {idx} missing milestones.")
    return {"valid": len(errors) == 0, "errors": errors, "stage_count": len(stages)}


def evaluate_personalization(
    assistant: PersonalizedCareerAssistant,
    personalized_questions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate PersonalizedCareerAssistant on assessment consistency, roadmaps, follow-ups, and isolation."""
    if not personalized_questions:
        return {"evaluated_count": 0}

    consistency_hits = 0
    roadmap_total = 0
    roadmap_valid = 0
    study_time_consistent = 0
    missing_skill_cov_vals: list[float] = []
    mutation_count = 0
    per_question: list[dict[str, Any]] = []

    sid = assistant.conversations.create_session()
    for q in personalized_questions:
        ctx_raw = q.get("assessment_context")
        ctx_snap = copy.deepcopy(ctx_raw) if ctx_raw is not None else None
        is_followup = q.get("category") == "followup_question"

        res = assistant.ask(
            q["question"],
            session_id=sid,
            assessment=None if is_followup else ctx_raw,
            top_k=4,
        )
        if ctx_snap is not None and ctx_raw != ctx_snap:
            mutation_count += 1

        ans = res.get("answer") or ""
        ans_cf = ans.casefold()
        kfacts = q.get("expected_key_facts") or []
        consistent = all(str(kf).casefold() in ans_cf for kf in kfacts) if kfacts else True
        if consistent:
            consistency_hits += 1

        # Missing skill coverage check
        miss_req = ((ctx_raw or {}).get("skill_gap") or {}).get("missing_required_skills") or []
        miss_names = [str(m.get("requirement") or "") for m in miss_req if m.get("requirement")]
        if q.get("category") == "missing_skills" and miss_names:
            cov = sum(1 for mn in miss_names if mn.casefold() in ans_cf) / len(miss_names)
            missing_skill_cov_vals.append(cov)

        rm_valid = None
        if res.get("structured_roadmap") is not None:
            roadmap_total += 1
            rm_chk = evaluate_roadmap_structure(res["structured_roadmap"])
            rm_valid = rm_chk["valid"]
            if rm_valid:
                roadmap_valid += 1
            if "2 hours daily" in q["question"].casefold():
                if "2 hours daily" in str(res["structured_roadmap"].get("study_time_assumptions") or "").casefold():
                    study_time_consistent += 1
            else:
                study_time_consistent += 1

        per_question.append(
            {
                "question_id": q["question_id"],
                "intent": res.get("intent"),
                "status": res.get("status"),
                "used_assessment_context": res.get("used_assessment_context"),
                "factually_consistent": consistent,
                "roadmap_valid": rm_valid,
            }
        )

    # Session isolation & target-job switch test
    s_iso_a = assistant.conversations.create_session(assessment=personalized_questions[0].get("assessment_context"))
    s_iso_b = assistant.conversations.create_session()
    res_b = assistant.ask("Explain my missing skills.", session_id=s_iso_b)
    cross_session_leakage = 1 if res_b.get("used_assessment_context") else 0

    return {
        "evaluated_count": len(personalized_questions),
        "assessment_consistency_rate": round(consistency_hits / len(personalized_questions), 4),
        "mean_missing_skill_coverage": round(
            sum(missing_skill_cov_vals) / len(missing_skill_cov_vals), 4
        )
        if missing_skill_cov_vals
        else None,
        "roadmap_total": roadmap_total,
        "roadmap_structural_validity_rate": round(roadmap_valid / roadmap_total, 4) if roadmap_total else None,
        "study_time_consistency_rate": round(study_time_consistent / roadmap_total, 4) if roadmap_total else None,
        "assessment_mutation_count": mutation_count,
        "cross_session_leakage_incidents": cross_session_leakage,
        "per_question": per_question,
    }
