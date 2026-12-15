"""Automated tests and 10-case evaluation for Phase 5 Job-Specific Feature Engineering."""

from __future__ import annotations

import json
from pathlib import Path

from AI.Feature_Engineering import (
    JOB_FEATURE_SCHEMA_VERSION,
    JOB_READINESS_FEATURE_NAMES,
    LEAKAGE_FORBIDDEN_KEYS,
    V2_CORE_FEATURE_NAMES,
    compute_non_overlapping_experience_years,
    extract_job_readiness_features,
    validate_feature_payload,
)


def _match_stub(
    req_cov: float | None,
    pref_cov: float | None,
    overall: float | None,
    *,
    missing_req: int = 0,
    missing_pref: int = 0,
    matched: list[dict] | None = None,
    partial: list[dict] | None = None,
    alt_results: list[dict] | None = None,
) -> dict:
    m_list = list(matched or [])
    p_list = list(partial or [])
    all_m = m_list + p_list
    return {
        "required_coverage": req_cov,
        "preferred_coverage": pref_cov,
        "overall_skill_compatibility": overall,
        "matched_skills": m_list,
        "partial_matches": p_list,
        "missing_required_skills": [{}] * missing_req,
        "missing_preferred_skills": [{}] * missing_pref,
        "alternative_group_results": list(alt_results or []),
        "matching_summary": {
            "missing_required_count": missing_req,
            "missing_preferred_count": missing_pref,
            "tier_breakdown": {
                "exact": sum(1 for x in all_m if x.get("matching_tier") == "exact"),
                "graph": sum(1 for x in all_m if x.get("matching_tier") == "graph"),
                "semantic": sum(1 for x in all_m if x.get("matching_tier") == "semantic"),
            },
        },
    }


def _jd_stub(
    *,
    domain: str = "software_development",
    seniority: str = "mid",
    min_years: float | None = 3.0,
    negated_exp: bool = False,
    edu_level: str | None = "Bachelor's",
    edu_required: bool | None = True,
    certs: list[str] | None = None,
    skill_spec: list[dict] | None = None,
) -> dict:
    return {
        "job_id": "jd_test",
        "domain": domain,
        "seniority": seniority,
        "experience_requirements": {
            "min_years": min_years,
            "max_years": None,
            "raw_mentions": [],
            "skill_specific": list(skill_spec or []),
            "negated_mentions": ["No prior experience required"] if negated_exp else [],
        },
        "education_requirements": {
            "minimum_level": edu_level,
            "fields_of_study": [],
            "raw_mentions": [],
            "is_required": edu_required,
        },
        "certifications": [{"name": c} for c in (certs or [])],
    }


def test_overlapping_employment_intervals_not_double_counted() -> None:
    cand = {
        "work_experience": [
            {"title": "Backend Engineer", "dates": "Jan 2020 - Dec 2022"},
            {"title": "Freelance Python Dev", "dates": "Jan 2021 - Dec 2023"},
        ]
    }
    yrs = compute_non_overlapping_experience_years(cand)
    # Merged span Jan 2020 - Dec 2023 is 47 months (~3.92 yrs), NOT 3+3=6 yrs
    assert yrs is not None and 3.8 <= yrs <= 4.1


def test_missing_information_distinct_from_genuine_zero() -> None:
    # Missing experience & education -> None (not 0.0)
    cand_missing = {"candidate_id": "c_miss", "skills": []}
    jd = _jd_stub(min_years=2.0, edu_level="Bachelor's", edu_required=True, certs=["AWS Certified"])
    match = _match_stub(0.0, None, 0.0, missing_req=2)
    res = extract_job_readiness_features(cand_missing, jd, match)
    assert validate_feature_payload(res) == []
    assert res["features"]["experience_years"] is None
    assert res["features"]["experience_gap"] is None
    assert res["features"]["education_match"] is None
    assert res["features"]["optional_skill_coverage"] is None
    assert res["features"]["certification_match"] is None
    assert res["features"]["ood_distance_feature"] is None
    assert not any("Phase 7" in w for w in res.get("extraction_warnings", []))
    assert res["missing_feature_flags"]["experience_years"] is True

    # Genuine 0.0 experience and empty certifications list -> 0.0, not None
    cand_zero = {
        "candidate_id": "c_zero",
        "skills": [],
        "experience_duration_years": 0.0,
        "certifications": [],
        "education_level": "Associate",
    }
    res_zero = extract_job_readiness_features(cand_zero, jd, match)
    assert res_zero["features"]["experience_years"] == 0.0
    assert res_zero["features"]["experience_gap"] == -2.0
    assert res_zero["features"]["education_match"] == 0.5
    assert res_zero["features"]["certification_match"] == 0.0


def test_data_leakage_prevention_determinism_and_json_serialization() -> None:
    cand = {
        "candidate_id": "cand_leak_1",
        "name": "Private Name",
        "email": "private@example.com",
        "human_readiness_label": "Job Ready",
        "adjudicated_final_label": "Job Ready",
        "reviewer_id": "reviewer_1",
        "split": "train",
        "sampling_bucket": "likely_strong",
        "skills": ["Python", "SQL"],
        "experience_duration_years": 4.0,
        "seniority": "senior",
        "education_level": "Master's",
        "previous_roles": ["Senior Software Engineer"],
        "certifications": ["AWS Certified Solutions Architect"],
    }
    jd = _jd_stub(seniority="mid", min_years=3.0, certs=["AWS Certified"])
    match = _match_stub(1.0, 1.0, 1.0, matched=[{"matching_tier": "exact"}, {"matching_tier": "exact"}])

    r1 = extract_job_readiness_features(cand, jd, match)
    r2 = extract_job_readiness_features(cand, jd, match)
    assert r1 == r2
    assert r1["schema_version"] == JOB_FEATURE_SCHEMA_VERSION
    assert validate_feature_payload(r1) == []
    assert not (set(r1["feature_names"]) & LEAKAGE_FORBIDDEN_KEYS)
    assert r1["metadata"] == {"candidate_id": "cand_leak_1", "job_id": "jd_test"}
    assert len(r1["v2_core_feature_vector"]) == 13
    json.loads(json.dumps(r1))


def test_10_synthetic_cases_expected_features() -> None:
    cases = [
        # 1. Strong Software
        ({"skills": ["Python", "SQL"], "experience_duration_years": 5.0, "education_level": "Master's", "seniority": "senior", "previous_roles": ["Software Engineer"], "certifications": ["AWS Certified"]}, _jd_stub(seniority="mid", min_years=3.0, certs=["AWS Certified"]), _match_stub(1.0, 1.0, 1.0, matched=[{"matching_tier": "exact"}]), {"essential_skill_coverage": 1.0, "experience_gap": 2.0, "education_match": 1.0, "seniority_match": 1.0, "domain_match": 1, "certification_match": 1.0}),
        # 2. Partial AI/ML (graph + semantic)
        ({"skills": ["PyTorch"], "experience_duration_years": 2.0, "education_level": "Bachelor's", "seniority": "junior", "previous_roles": ["ML Engineer"]}, _jd_stub(domain="ai_ml", seniority="mid", min_years=3.0, edu_level="Master's"), _match_stub(0.5, None, 0.5, missing_req=1, partial=[{"matching_tier": "graph", "assigned_credit": 0.75}, {"matching_tier": "semantic", "semantic_similarity": 0.72}]), {"essential_skill_coverage": 0.5, "optional_skill_coverage": None, "graph_proximity_score": 0.75, "semantic_similarity_score": 0.72, "experience_gap": -1.0, "education_match": 0.5, "seniority_match": 0.5, "domain_match": 1}),
        # 3. Weak Data Analytics
        ({"skills": ["HTML"], "experience_duration_years": 0.0, "education_level": "Associate", "seniority": "entry", "previous_roles": ["Support"]}, _jd_stub(domain="data_science_analytics", seniority="senior", min_years=5.0, edu_level="Master's"), _match_stub(0.0, 0.0, 0.0, missing_req=3, missing_pref=1), {"essential_skill_coverage": 0.0, "experience_gap": -5.0, "education_match": 0.0, "seniority_match": 0.0, "domain_match": 0}),
        # 4. Negated JD experience
        ({"skills": ["Python"], "experience_duration_years": 1.0, "seniority": "entry"}, _jd_stub(min_years=None, negated_exp=True, edu_required=False, seniority="entry"), _match_stub(1.0, None, 1.0), {"experience_gap": 1.0, "education_match": None, "seniority_match": 1.0}),
        # 5. Skill-specific experience met
        ({"skills": ["Python", "SQL"], "experience_duration_years": 4.0}, _jd_stub(min_years=3.0, skill_spec=[{"skill": "Python", "min_years": 3.0}, {"skill": "SQL", "min_years": 5.0}]), _match_stub(1.0, None, 1.0), {"skill_specific_experience_met": 0.5, "experience_gap": 1.0}),
        # 6. Alternative group ratio
        ({"skills": ["Java"]}, _jd_stub(), _match_stub(1.0, None, 1.0, alt_results=[{"satisfied": True}, {"satisfied": False}]), {"alternative_group_satisfied_ratio": 0.5}),
        # 7. Missing candidate info
        ({"skills": []}, _jd_stub(), _match_stub(0.0, None, 0.0, missing_req=2), {"experience_years": None, "experience_gap": None, "education_match": None, "seniority_match": None}),
        # 8. Unspecified JD seniority
        ({"skills": ["Docker"], "seniority": "mid", "previous_roles": ["DevOps Engineer"]}, _jd_stub(domain="cloud_devops", seniority="unspecified"), _match_stub(1.0, None, 1.0), {"seniority_match": None, "domain_match": 1}),
        # 9. Missing required skills in JD (preferred-only)
        ({"skills": ["SQL"], "experience_duration_years": 2.0}, _jd_stub(min_years=2.0), _match_stub(None, 1.0, 1.0), {"essential_skill_coverage": None, "optional_skill_coverage": 1.0, "overall_skill_compatibility": 1.0, "experience_gap": 0.0}),
        # 10. Cybersecurity lead match
        ({"skills": ["AWS", "Python"], "experience_duration_years": 8.0, "seniority": "lead", "previous_roles": ["Lead Cybersecurity Engineer"], "certifications": ["CISSP"]}, _jd_stub(domain="cybersecurity", seniority="lead", min_years=6.0, certs=["CISSP", "AWS Certified"]), _match_stub(1.0, None, 1.0), {"seniority_match": 1.0, "domain_match": 1, "certification_match": 0.5, "experience_gap": 2.0}),
    ]
    for idx, (cand, jd, match, expected) in enumerate(cases):
        res = extract_job_readiness_features(cand, jd, match)
        assert validate_feature_payload(res) == [], f"Case {idx} schema failed"
        for k, v in expected.items():
            assert res["features"][k] == v, f"Case {idx} key={k}: got {res['features'][k]}, expected {v}"


def test_v2_final_feature_schema_alignment_and_backward_compatibility() -> None:
    schema_path = Path("Datasets/Processed/V2_Final/metadata/feature_schema.json")
    if schema_path.exists():
        v2_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        v2_names = tuple(f["name"] for f in v2_schema["features"])
        assert V2_CORE_FEATURE_NAMES == v2_names

    # Occupation-based ReadinessFeatureExtractor and Road2HirePipeline remain untouched
    from AI.Readiness_Model.feature_extractor import ReadinessFeatureExtractor, get_feature_names
    from AI.Pipeline import Road2HirePipeline
    assert len(get_feature_names()) == 9
    assert ReadinessFeatureExtractor is not None
    assert hasattr(Road2HirePipeline, "run")
