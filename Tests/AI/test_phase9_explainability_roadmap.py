"""Automated tests for Phase 9 SHAP Explainability, OOD Detection & Job Roadmaps."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.pipeline import Pipeline

from AI.Pipeline.roadmap_generator import RoadmapGenerator
from AI.Readiness_Model.job_ood_detector import (
    JobSpecificOODDetector,
    predict_with_ood_and_reliability,
)
from AI.Readiness_Model.job_readiness_trainer import (
    SELECTED_11_FEATURES,
    build_feature_matrix,
)
from AI.Readiness_Model.job_shap_explainer import JobReadinessSHAPExplainer


def _train_stub_hgb():
    rng = np.random.RandomState(42)
    rows, y = [], []
    for i in range(45):
        c = i % 3
        if c == 2:
            rows.append({"essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8, "missing_essential_count": 0, "missing_optional_count": 0, "total_candidate_skills": 7, "semantic_similarity_score": 0.85, "graph_proximity_score": 0.7, "exact_match_count": 3, "experience_years": 4.0 + rng.uniform(0, 2), "experience_gap": 1.0, "domain_match": 1})
            y.append("Job Ready")
        elif c == 1:
            rows.append({"essential_skill_coverage": 0.5, "optional_skill_coverage": None, "missing_essential_count": 1, "missing_optional_count": 1, "total_candidate_skills": 4, "semantic_similarity_score": 0.5, "graph_proximity_score": 0.0, "exact_match_count": 1, "experience_years": 2.0, "experience_gap": -1.0, "domain_match": 1})
            y.append("Developing")
        else:
            rows.append({"essential_skill_coverage": 0.1, "optional_skill_coverage": 0.0, "missing_essential_count": 3, "missing_optional_count": 2, "total_candidate_skills": 2, "semantic_similarity_score": 0.1, "graph_proximity_score": 0.0, "exact_match_count": 0, "experience_years": None, "experience_gap": None, "domain_match": 0})
            y.append("Not Ready")
    X = build_feature_matrix(rows, SELECTED_11_FEATURES)
    pipe = Pipeline([("clf", HistGradientBoostingClassifier(max_iter=30, max_depth=3, random_state=42))])
    pipe.fit(X, np.array(y, dtype=object))
    return pipe, X


def test_shap_additivity_multiclass_and_reproducibility() -> None:
    pipe, X_tr = _train_stub_hgb()
    expl = JobReadinessSHAPExplainer(pipe, X_tr, feature_names=SELECTED_11_FEATURES)

    global_imp = expl.compute_global_importance()
    assert len(global_imp["global_importance"]) == len(SELECTED_11_FEATURES)
    assert set(global_imp["classes"]) == {"Not Ready", "Developing", "Job Ready"}

    payload = {
        "features": {
            "essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8,
            "missing_essential_count": 0, "missing_optional_count": 0,
            "total_candidate_skills": 7, "semantic_similarity_score": 0.85,
            "graph_proximity_score": 0.7, "exact_match_count": 3,
            "experience_years": 5.0, "experience_gap": 1.0, "domain_match": 1,
        }
    }
    e1 = expl.explain(payload)
    e2 = expl.explain(payload)
    assert e1 == e2
    assert e1["additivity_check"]["verified"] is True
    assert e1["additivity_check"]["max_abs_error"] < 1e-6
    assert set(e1["shap_contributions"].keys()) == {"Not Ready", "Developing", "Job Ready"}
    assert set(e1["raw_model_scores"].keys()) == {"Not Ready", "Developing", "Job Ready"}


def test_ood_detection_missing_extreme_and_abstention() -> None:
    pipe, X_tr = _train_stub_hgb()
    ood = JobSpecificOODDetector(feature_names=SELECTED_11_FEATURES).fit(X_tr)

    extreme = {
        "features": {
            "essential_skill_coverage": 0.9, "optional_skill_coverage": 0.8,
            "missing_essential_count": 0, "missing_optional_count": 0,
            "total_candidate_skills": 7, "semantic_similarity_score": 0.85,
            "graph_proximity_score": 0.7, "exact_match_count": 3,
            "experience_years": 45.0, "experience_gap": 40.0, "domain_match": 1,
        }
    }
    res_ext = predict_with_ood_and_reliability(pipe, ood, extreme)
    assert res_ext["ood"]["is_ood"] is True
    assert res_ext["should_abstain"] is True
    assert res_ext["reliability_status"] == "ood_abstain"

    sparse = {"features": {"domain_match": 0, "total_candidate_skills": 1}}
    res_sp = predict_with_ood_and_reliability(pipe, ood, sparse)
    assert res_sp["should_abstain"] is True
    assert res_sp["reliability_status"] == "insufficient_evidence_abstain"

    invalid = {}
    res_inv = predict_with_ood_and_reliability(pipe, ood, invalid)
    assert res_inv["should_abstain"] is True
    assert res_inv["reliability_status"] == "invalid_payload_abstain"


def test_job_roadmap_prioritization_determinism_distinct_jds_and_resource_integrity(tmp_path: Path) -> None:
    csv_path = tmp_path / "resources.csv"
    csv_path.write_text(
        "Resource_Id,Skill_Name,Category,Provider,Course_Title,Difficulty,Duration_Hours,Certificate,Course_URL\n"
        "1,Docker,Cloud,TestProvider,Docker Basics,Beginner,5,No,https://example.com/docker\n",
        encoding="utf-8",
    )

    rg = RoadmapGenerator()
    jd1 = {"job_id": "j1", "job_title": "Backend Engineer", "domain": "software_development"}
    m1 = {
        "job_id": "j1",
        "job_title": "Backend Engineer",
        "missing_required_skills": [{"requirement": "Docker"}, {"requirement": "UnlistedInternalSkill"}],
        "partial_matches": [{"candidate_skill": "MySQL", "target_requirement": "PostgreSQL", "graph_relationship": "related_skill", "assigned_credit": 0.7}],
        "missing_preferred_skills": [{"requirement": "Redis"}],
    }
    rm1_a = rg.generate_job_roadmap(m1, jd1, resources_path=csv_path)
    rm1_b = rg.generate_job_roadmap(m1, jd1, resources_path=csv_path)
    assert rm1_a == rm1_b
    assert rm1_a["stages"][0]["items"][0]["priority"] == "essential_core"
    assert rm1_a["stages"][1]["items"][0]["priority"] == "partial_gap_upgrade"
    assert rm1_a["stages"][2]["items"][0]["priority"] == "advanced_optional"
    assert rm1_a["resource_policy"]["verified_online_count"] == 0

    # Check resource integrity: Docker has unverified_offline resource, UnlistedInternalSkill has []
    s1_by_name = {it["skill_name"]: it for it in rm1_a["stages"][0]["items"]}
    assert s1_by_name["Docker"]["learning_resources"][0]["verification_status"] == "unverified_offline"
    assert s1_by_name["UnlistedInternalSkill"]["learning_resources"] == []

    # Different JD produces distinct roadmap
    jd2 = {"job_id": "j2", "job_title": "ML Engineer", "domain": "ai_ml"}
    m2 = {"job_id": "j2", "job_title": "ML Engineer", "missing_required_skills": [{"requirement": "PyTorch"}], "partial_matches": [], "missing_preferred_skills": []}
    rm2 = rg.generate_job_roadmap(m2, jd2, resources_path=csv_path)
    assert rm1_a["stages"][0]["items"][0]["skill_name"] != rm2["stages"][0]["items"][0]["skill_name"]

    # Backward compatibility with occupation-based roadmap
    occ_rm = rg.generate_roadmap({"missing_essential_skills": [], "partially_matched_skills": [], "missing_optional_skills": []}, "Software Developer", "http://data.europa.eu/esco/occupation/test")
    assert occ_rm.target_occupation_title == "Software Developer"
