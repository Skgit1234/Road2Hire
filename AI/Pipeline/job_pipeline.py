"""Phase 10 Unified Job-Specific AI/ML Pipeline (analyze_resume_for_job)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import joblib

from AI.Feature_Engineering import extract_job_readiness_features
from AI.Job_Description_Processing import parse_job_description
from AI.Job_Matching import HybridJobMatcher, match_resume_to_job
from AI.Pipeline.pipeline import (
    Road2HirePipeline,
    ResumeValidationError,
    get_pipeline,
)
from AI.Pipeline.roadmap_generator import RoadmapGenerator
from AI.Readiness_Model.job_ood_detector import JobSpecificOODDetector
from AI.Readiness_Model.job_readiness_trainer import (
    DEFAULT_V2_FINAL_ROOT,
    SELECTED_11_FEATURES,
    build_feature_matrix,
    load_v2_train_val_datasets,
)
from AI.Readiness_Model.job_shap_explainer import JobReadinessSHAPExplainer
from AI.Readiness_Model.phase8_optimizer import DEFAULT_PHASE8_EXPORT_DIR
from AI.Skill_Extraction.skill_extractor import (
    SHARED_TECH_SKILL_SYNONYMS,
    extract_skills,
    load_shared_skill_vocabulary,
)

JOB_PIPELINE_SCHEMA_VERSION = "2.0.0"
JOB_PIPELINE_VERSION = "2.0.0"

JOB_PIPELINE_LIMITATIONS = [
    "Skill compatibility is a heuristic structural/semantic score, not a calibrated hiring probability.",
    "Experimental job-specific readiness model was trained on weak-supervision targets (0/578 genuine human labels available).",
    "Class probabilities are uncalibrated model scores and must not be presented as employment or hiring probabilities.",
    "Learning resources from Learning_Resources.csv are marked unverified_offline unless externally verified.",
]


def _build_jd_knowledge_graph_viz(
    matching_result: dict[str, Any],
    job_requirements: dict[str, Any],
) -> dict[str, Any]:
    """Build lightweight JSON-serializable knowledge graph data for frontend visualization."""
    job_title = job_requirements.get("job_title") or "Target Job"
    nodes: list[dict[str, Any]] = [
        {"id": "job::target", "label": job_title, "type": "target_job"}
    ]
    edges: list[dict[str, Any]] = []
    seen_nodes: set[str] = {"job::target"}

    def _add_node(nid: str, label: str, ntype: str, **extra: Any) -> None:
        if nid not in seen_nodes:
            seen_nodes.add(nid)
            nodes.append({"id": nid, "label": label, "type": ntype, **extra})

    for m in matching_result.get("matched_skills") or []:
        req = str(m.get("target_requirement") or "")
        nid = f"skill::{req.casefold()}"
        _add_node(nid, req, "matched_skill", tier=m.get("matching_tier"), credit=m.get("assigned_credit"))
        edges.append({"source": nid, "target": "job::target", "relation": "matched", "category": m.get("requirement_category")})

    for m in matching_result.get("partial_matches") or []:
        req = str(m.get("target_requirement") or "")
        cand = str(m.get("candidate_skill") or "")
        t_id = f"skill::{req.casefold()}"
        c_id = f"cand_skill::{cand.casefold()}"
        _add_node(t_id, req, "partial_target_skill", tier=m.get("matching_tier"), credit=m.get("assigned_credit"))
        _add_node(c_id, cand, "candidate_skill")
        edges.append({"source": c_id, "target": t_id, "relation": m.get("graph_relationship") or "partial_match"})
        edges.append({"source": t_id, "target": "job::target", "relation": "partial", "category": m.get("requirement_category")})

    for m in matching_result.get("missing_required_skills") or []:
        req = str(m.get("requirement") or "")
        nid = f"skill::{req.casefold()}"
        _add_node(nid, req, "missing_required_skill")
        edges.append({"source": nid, "target": "job::target", "relation": "missing_required"})

    for m in matching_result.get("missing_preferred_skills") or []:
        req = str(m.get("requirement") or "")
        nid = f"skill::{req.casefold()}"
        _add_node(nid, req, "missing_preferred_skill")
        edges.append({"source": nid, "target": "job::target", "relation": "missing_preferred"})

    return {
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "node_count": len(nodes),
            "edge_count": len(edges),
        },
    }


def _extract_candidate_from_pdf(
    resume_path: str | Path,
    pipeline: Road2HirePipeline | None = None,
) -> dict[str, Any]:
    """Validate and extract candidate profile from a PDF using existing Road2HirePipeline."""
    if resume_path is None or (isinstance(resume_path, str) and not resume_path.strip()):
        raise ResumeValidationError("Resume path must be a non-empty string or Path object.")
    if not isinstance(resume_path, (str, Path)):
        raise ResumeValidationError(f"Expected string or Path, got {type(resume_path).__name__}")

    path = Path(resume_path)
    if not path.is_file():
        raise ResumeValidationError(f"Resume file not found: {path}")
    if path.suffix.casefold() != ".pdf":
        raise ResumeValidationError(f"Expected a .pdf file, got: {path.suffix!r}")
    if path.stat().st_size == 0:
        raise ResumeValidationError(f"Resume file is empty (0 bytes): {path}")

    pipe = pipeline if pipeline is not None else get_pipeline()
    try:
        res = pipe.model.predict(path)
    except Exception as exc:
        raise ResumeValidationError(f"Failed to process resume '{path}': {exc}") from exc

    if res.get("status") == "error":
        raise ResumeValidationError(str(res.get("error") or "Resume extraction failed."))

    profile = res.get("candidate_profile") or {}
    base_skills = list(res.get("esco_mapped_skills") or res.get("extracted_skills") or [])
    sections = res.get("sections") or {}
    if isinstance(sections, dict) and sections:
        taxonomy = getattr(pipe.model, "_taxonomy", None)
        shared_vocab = load_shared_skill_vocabulary(taxonomy=taxonomy, include_alt_labels=True)
        shared_extracted = extract_skills(
            {"sections": sections},
            vocabulary=shared_vocab,
            synonyms=SHARED_TECH_SKILL_SYNONYMS,
        )
        seen_names = {
            (
                item.get("esco_preferred_label")
                or item.get("ESCO_Skill_Name")
                or item.get("skill")
                or ""
            ).strip().casefold()
            for item in base_skills
            if isinstance(item, dict)
        }
        seen_names.update(
            item.strip().casefold()
            for item in base_skills
            if isinstance(item, str) and item.strip()
        )
        for extra in shared_extracted.get("skills") or []:
            sname = str(extra.get("skill") or "").strip()
            if sname and sname.casefold() not in seen_names:
                seen_names.add(sname.casefold())
                base_skills.append(extra)

    return {
        "candidate_id": profile.get("candidate_id"),
        "skills": base_skills,
        "work_experience": profile.get("experience") or [],
        "experience_duration_years": profile.get("total_experience_years"),
        "education_level": profile.get("education_level"),
        "education": profile.get("education") or [],
        "seniority": profile.get("seniority") or "unspecified",
        "certifications": profile.get("certifications") or [],
        "previous_roles": profile.get("roles") or [],
        "raw_occupation_recommendations": res.get("recommended_occupations") or [],
    }


def analyze_resume_for_job(
    resume_input: str | Path | dict[str, Any],
    job_description: str,
    *,
    enable_experimental_readiness: bool = False,
    model_dir: Path = DEFAULT_PHASE8_EXPORT_DIR,
    v2_final_root: Path = DEFAULT_V2_FINAL_ROOT,
    job_id: str | None = None,
    job_title: str | None = None,
    pipeline: Road2HirePipeline | None = None,
    matcher: HybridJobMatcher | None = None,
) -> dict[str, Any]:
    """Run the unified Phase 10 job-specific AI/ML analysis pipeline.

    Experimental readiness prediction is disabled by default (`enable_experimental_readiness=False`).
    """
    t_start = time.perf_counter()
    warnings: list[str] = []
    timings: dict[str, float] = {}

    # 1. Candidate Profile Extraction
    t0 = time.perf_counter()
    if isinstance(resume_input, dict):
        candidate_profile = dict(resume_input)
    else:
        candidate_profile = _extract_candidate_from_pdf(resume_input, pipeline=pipeline)
    timings["candidate_extraction_sec"] = round(time.perf_counter() - t0, 4)

    # 2. Job Description Extraction
    t1 = time.perf_counter()
    jd_req = parse_job_description(job_description, job_id=job_id, job_title=job_title)
    timings["jd_extraction_sec"] = round(time.perf_counter() - t1, 4)
    warnings.extend(jd_req.get("extraction_warnings") or [])

    if jd_req.get("extraction_status") in ("empty_input", "invalid_input"):
        return {
            "schema_version": JOB_PIPELINE_SCHEMA_VERSION,
            "pipeline_version": JOB_PIPELINE_VERSION,
            "analysis_mode": "job_description",
            "status": "error",
            "error": {
                "error_code": "INVALID_JOB_DESCRIPTION",
                "message": "Job description is empty or invalid.",
            },
            "candidate_profile": candidate_profile,
            "job_requirements": jd_req,
            "warnings": warnings,
            "limitations": JOB_PIPELINE_LIMITATIONS,
        }

    # 3 & 4. Hybrid Matching + Skill Gap
    t2 = time.perf_counter()
    match_res = match_resume_to_job(candidate_profile, jd_req, matcher=matcher)
    timings["hybrid_matching_sec"] = round(time.perf_counter() - t2, 4)
    warnings.extend(match_res.get("matching_warnings") or [])

    # 5. Job-Specific Feature Engineering
    t3 = time.perf_counter()
    feat_payload = extract_job_readiness_features(candidate_profile, jd_req, match_res)
    timings["feature_engineering_sec"] = round(time.perf_counter() - t3, 4)
    warnings.extend(feat_payload.get("extraction_warnings") or [])

    # 6. Experimental Readiness + OOD + SHAP (strictly opt-in, never substitutes legacy model)
    t4 = time.perf_counter()
    readiness_block: dict[str, Any]
    ood_block: dict[str, Any] | None = None
    shap_block: dict[str, Any] | None = None

    if not enable_experimental_readiness:
        readiness_block = {
            "enabled": False,
            "experimental": True,
            "production_active": False,
            "status": "disabled_by_default",
            "predicted_class": None,
            "class_probabilities": {},
            "note": (
                "Experimental job-specific readiness model is disabled by default. "
                "Set enable_experimental_readiness=True to opt in."
            ),
        }
    else:
        meta_path = model_dir / "metadata.json"
        model_path = model_dir / "model.joblib"
        if not meta_path.exists() or not model_path.exists():
            msg = (
                f"Experimental model artifacts missing at {model_dir}. "
                "Regenerate locally via: .\\.venv\\Scripts\\python.exe -m AI.Readiness_Model.phase8_optimizer"
            )
            warnings.append(msg)
            readiness_block = {
                "enabled": True,
                "experimental": True,
                "production_active": False,
                "status": "artifact_missing",
                "predicted_class": None,
                "class_probabilities": {},
                "note": msg,
            }
        else:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if tuple(meta.get("feature_names") or []) != SELECTED_11_FEATURES:
                raise ValueError("Experimental model metadata feature_names mismatch.")
            if not meta.get("experimental", True) or meta.get("production_active", False):
                raise ValueError("Refusing to load non-experimental or misconfigured model artifact.")

            pipe_model = joblib.load(model_path)
            X_train_bg: Any = None
            ood_det: JobSpecificOODDetector | None = None
            try:
                ds = load_v2_train_val_datasets(v2_final_root)
                X_train_bg = build_feature_matrix(ds["train_rows"], SELECTED_11_FEATURES)
                ood_det = JobSpecificOODDetector(feature_names=SELECTED_11_FEATURES).fit(X_train_bg)
            except Exception as exc:
                warnings.append(f"Training OOD background unavailable ({exc}); running SHAP without OOD fit.")
                X_train_bg = build_feature_matrix([feat_payload["features"]], SELECTED_11_FEATURES)

            explainer = JobReadinessSHAPExplainer(
                pipe_model, X_train_bg, feature_names=SELECTED_11_FEATURES, ood_detector=ood_det
            )
            exp_out = explainer.explain(feat_payload)
            rel = exp_out["reliability"]
            ood_block = rel.get("ood")
            readiness_block = {
                "enabled": True,
                "experimental": True,
                "production_active": False,
                "model_name": meta.get("model_name"),
                "label_provenance": meta.get("label_provenance"),
                "status": rel["reliability_status"],
                "should_abstain": rel["should_abstain"],
                "abstention_reasons": rel.get("abstention_reasons") or [],
                "predicted_class": exp_out["predicted_class"],
                "class_probabilities": exp_out["class_probabilities"],
                "raw_model_scores": exp_out["raw_model_scores"],
                "evidence_completeness": rel["evidence_completeness"],
                "probability_disclaimer": rel.get("probability_disclaimer"),
            }
            shap_block = {
                "shap_base_values": exp_out["shap_base_values"],
                "shap_contributions": exp_out["shap_contributions"],
                "top_positive_factors": exp_out["top_positive_factors"],
                "top_negative_factors": exp_out["top_negative_factors"],
                "waterfall_data": exp_out["waterfall_data"],
                "additivity_check": exp_out["additivity_check"],
                "human_readable_summary": exp_out["human_readable_summary"],
            }
    timings["readiness_and_explainability_sec"] = round(time.perf_counter() - t4, 4)

    # 7. Personalized Job-Specific Learning Roadmap (always generated)
    t5 = time.perf_counter()
    roadmap = RoadmapGenerator().generate_job_roadmap(match_res, jd_req)
    kg_viz = _build_jd_knowledge_graph_viz(match_res, jd_req)
    timings["roadmap_and_graph_sec"] = round(time.perf_counter() - t5, 4)
    timings["total_sec"] = round(time.perf_counter() - t_start, 4)

    status = "success_with_warnings" if warnings else "success"
    return {
        "schema_version": JOB_PIPELINE_SCHEMA_VERSION,
        "pipeline_version": JOB_PIPELINE_VERSION,
        "analysis_mode": "job_description",
        "status": status,
        "candidate_profile": candidate_profile,
        "job_requirements": jd_req,
        "skill_gap": match_res,
        "features": feat_payload,
        "readiness_prediction": readiness_block,
        "ood_diagnostics": ood_block,
        "shap_explanation": shap_block,
        "knowledge_graph": kg_viz,
        "learning_roadmap": roadmap,
        "warnings": list(dict.fromkeys(warnings)),
        "limitations": JOB_PIPELINE_LIMITATIONS,
        "timings": timings,
    }
