"""Automated tests and synthetic evaluation for Phase 4 Hybrid Resume-JD Matching."""

from __future__ import annotations

import json
from types import SimpleNamespace

import networkx as nx
import pytest

from AI.Job_Description_Processing import parse_job_description
from AI.Job_Matching import (
    ANALYSIS_MODE_JD,
    HybridJobMatcher,
    JOB_MATCHING_SCHEMA_VERSION,
    match_resume_to_job,
    validate_match_result,
)


def _make_stub_graph() -> SimpleNamespace:
    g = nx.MultiDiGraph()
    uri_cand_narrow = "http://data.europa.eu/esco/skill/pytorch"
    uri_target_broad = "http://data.europa.eu/esco/skill/deep_learning"
    uri_cand_rel = "http://data.europa.eu/esco/skill/mysql"
    uri_target_rel = "http://data.europa.eu/esco/skill/postgres"
    g.add_edge(uri_cand_narrow, uri_target_broad, relation="broader_skill")
    g.add_edge(uri_cand_rel, uri_target_rel, relation="related_skill")
    return SimpleNamespace(graph=g)


def _make_stub_embedder(vectors: dict[str, list[float]]):
    def _embed(labels: list[str]) -> dict[str, list[float]]:
        return {lbl.casefold(): vectors[lbl.casefold()] for lbl in labels if lbl.casefold() in vectors}
    return _embed


@pytest.fixture()
def unit_matcher() -> HybridJobMatcher:
    vecs = {
        "container orchestration": [1.0, 0.0, 0.0],
        "kubernetes": [0.95, 0.312, 0.0],  # cos sim ~ 0.95 (>= 0.82 -> confirmed 1.0)
        "data visualization": [0.0, 1.0, 0.0],
        "tableau": [0.0, 0.72, 0.694],       # cos sim ~ 0.72 (0.65..0.82 -> partial 0.5*0.72=0.36)
        "python": [0.5, 0.5, 0.707],
        "java": [0.9, 0.1, 0.42],
        "javascript": [0.9, 0.1, 0.42],    # KNOWN_DISTINCT_PAIRS with java -> 0.0
        "frontend": [0.8, 0.6, 0.0],
        "react": [0.76, 0.65, 0.0],          # KNOWN_RELATED_PAIRS with frontend -> partial even if high sim
    }
    return HybridJobMatcher(
        graph=_make_stub_graph(),
        embedder=_make_stub_embedder(vecs),
    )


def _jd_req(name: str, uri: str | None = None, cat: str = "required") -> dict:
    return {
        "original_mention": name,
        "normalized_name": name,
        "esco_skill_uri": uri,
        "esco_skill_name": name if uri else None,
        "requirement_category": cat,
        "source_evidence": f"Requires {name}",
        "mapping_method": "esco_preferred" if uri else "unmapped",
    }


def test_exact_uri_alias_and_unmapped_matching(unit_matcher: HybridJobMatcher) -> None:
    cand = {
        "candidate_id": "c1",
        "skills": [
            {"skill": "Python 3", "ESCO_Skill_Id": "http://data.europa.eu/esco/skill/py"},
            {"skill": "k8s"},
            {"skill": "CustomInternalFramework"},
        ],
    }
    jd = {
        "job_id": "j1",
        "job_title": "Backend Engineer",
        "required_skills": [
            _jd_req("Python", "http://data.europa.eu/esco/skill/py", "required"),
            _jd_req("Kubernetes", None, "required"),
            _jd_req("CustomInternalFramework", None, "required"),
        ],
        "preferred_skills": [],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    res = match_resume_to_job(cand, jd, matcher=unit_matcher)
    assert res["schema_version"] == JOB_MATCHING_SCHEMA_VERSION
    assert res["analysis_mode"] == ANALYSIS_MODE_JD
    assert validate_match_result(res) == []
    assert res["required_coverage"] == 1.0
    assert res["preferred_coverage"] is None
    assert res["overall_skill_compatibility"] == 1.0
    assert len(res["matched_skills"]) == 3
    assert all(m["matching_tier"] == "exact" for m in res["matched_skills"])


def test_esco_graph_and_semantic_tiers_and_related_distinct_guards(unit_matcher: HybridJobMatcher) -> None:
    cand = {
        "candidate_id": "c2",
        "skills": [
            {"skill": "PyTorch", "ESCO_Skill_Id": "http://data.europa.eu/esco/skill/pytorch"},
            {"skill": "MySQL", "ESCO_Skill_Id": "http://data.europa.eu/esco/skill/mysql"},
            {"skill": "Container Orchestration"},
            {"skill": "Data Visualization"},
            {"skill": "Frontend"},
        ],
    }
    jd = {
        "job_id": "j2",
        "job_title": "ML Platform Engineer",
        "required_skills": [
            _jd_req("Deep Learning", "http://data.europa.eu/esco/skill/deep_learning", "required"),
            _jd_req("Kubernetes", None, "required"),
        ],
        "preferred_skills": [
            _jd_req("PostgreSQL", "http://data.europa.eu/esco/skill/postgres", "preferred"),
            _jd_req("Tableau", None, "preferred"),
            _jd_req("React", None, "preferred"),
        ],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    res = match_resume_to_job(cand, jd, matcher=unit_matcher)
    assert validate_match_result(res) == []

    by_target = {m["target_requirement"]: m for m in (res["matched_skills"] + res["partial_matches"])}
    assert by_target["Deep Learning"]["matching_tier"] == "graph"
    assert by_target["Deep Learning"]["assigned_credit"] == 0.75
    assert by_target["PostgreSQL"]["matching_tier"] == "graph"
    assert by_target["PostgreSQL"]["assigned_credit"] == 0.7
    assert by_target["Kubernetes"]["matching_tier"] == "semantic"
    assert by_target["Kubernetes"]["assigned_credit"] == 1.0
    assert by_target["Tableau"]["matching_tier"] == "semantic"
    assert 0.3 < by_target["Tableau"]["assigned_credit"] < 0.5
    # KNOWN_RELATED_PAIRS safeguard: Frontend vs React must stay partial (< 1.0)
    assert by_target["React"]["assigned_credit"] < 1.0


def test_alternative_groups_duplicate_prevention_and_unclassified_isolation(unit_matcher: HybridJobMatcher) -> None:
    cand = {"candidate_id": "c3", "skills": [{"skill": "Python"}, {"skill": "SQL"}]}
    jd = {
        "job_id": "j3",
        "job_title": "Data Engineer",
        "required_skills": [
            _jd_req("Python", None, "required"),
            _jd_req("Java", None, "required"),
            _jd_req("SQL", None, "required"),
            _jd_req("SQL", None, "required"),  # duplicate requirement
        ],
        "preferred_skills": [],
        "unclassified_skills": [_jd_req("Docker", None, "unclassified")],
        "alternative_requirement_groups": [
            {"options": ["Python", "Java"], "requirement_category": "required", "source_evidence": "Python or Java"}
        ],
    }
    res = match_resume_to_job(cand, jd, matcher=unit_matcher)
    # 2 required units total: (Python OR Java) + SQL -> both satisfied -> 1.0!
    assert res["matching_summary"]["total_required_units"] == 2
    assert res["required_coverage"] == 1.0
    assert res["alternative_group_results"][0]["satisfied"] is True
    assert res["missing_required_skills"] == []


def test_empty_candidate_empty_jd_and_single_category_nulls(unit_matcher: HybridJobMatcher) -> None:
    empty_cand = {"candidate_id": "c_empty", "skills": []}
    jd_pref_only = {
        "job_id": "j_pref",
        "job_title": "Analyst",
        "required_skills": [],
        "preferred_skills": [_jd_req("SQL", None, "preferred")],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    r1 = match_resume_to_job(empty_cand, jd_pref_only, matcher=unit_matcher)
    assert r1["required_coverage"] is None
    assert r1["preferred_coverage"] == 0.0
    assert r1["overall_skill_compatibility"] == 0.0
    assert r1["matching_warnings"]

    empty_jd = {
        "job_id": "j_empty",
        "job_title": "Empty",
        "required_skills": [],
        "preferred_skills": [],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    r2 = match_resume_to_job({"skills": [{"skill": "Python"}]}, empty_jd, matcher=unit_matcher)
    assert r2["required_coverage"] is None
    assert r2["preferred_coverage"] is None
    assert r2["overall_skill_compatibility"] is None
    assert any("Insufficient job requirements" in w for w in r2["matching_warnings"])


def test_10_synthetic_resume_jd_pairs_expected_outcomes(unit_matcher: HybridJobMatcher) -> None:
    pairs = [
        # 1. Strong Software
        ({"skills": ["Python", "SQL", "Docker"]}, {"required_skills": [_jd_req("Python"), _jd_req("SQL")], "preferred_skills": [_jd_req("Docker", cat="preferred")]}, 1.0, 1.0),
        # 2. Partial AI/ML (PyTorch -> Deep Learning via graph 0.75)
        ({"skills": [{"skill": "PyTorch", "ESCO_Skill_Id": "http://data.europa.eu/esco/skill/pytorch"}]}, {"required_skills": [_jd_req("Deep Learning", "http://data.europa.eu/esco/skill/deep_learning"), _jd_req("Python")], "preferred_skills": []}, 0.3, 0.45),
        # 3. Weak Data Analytics (Java vs JavaScript distinct)
        ({"skills": ["JavaScript"]}, {"required_skills": [_jd_req("Java"), _jd_req("SQL")], "preferred_skills": []}, 0.0, 0.05),
        # 4. Strong Cloud (k8s alias)
        ({"skills": ["Docker", "k8s", "AWS"]}, {"required_skills": [_jd_req("Docker"), _jd_req("Kubernetes")], "preferred_skills": [_jd_req("AWS", cat="preferred")]}, 1.0, 1.0),
        # 5. Partial Cybersecurity (1 of 2 required, 0 of 1 preferred)
        ({"skills": ["Python"]}, {"required_skills": [_jd_req("Python"), _jd_req("AWS")], "preferred_skills": [_jd_req("Docker", cat="preferred")]}, 0.35, 0.40),
        # 6. Strong Alternative Group
        ({"skills": ["Java"]}, {"required_skills": [_jd_req("Python"), _jd_req("Java")], "preferred_skills": [], "alternative_requirement_groups": [{"options": ["Python", "Java"], "requirement_category": "required"}]}, 1.0, 1.0),
        # 7. Weak Cloud (no match)
        ({"skills": ["HTML"]}, {"required_skills": [_jd_req("Kubernetes"), _jd_req("Terraform")], "preferred_skills": []}, 0.0, 0.0),
        # 8. Partial Data Analytics (Tableau ~ Data Visualization semantic 0.36)
        ({"skills": ["SQL", "Data Visualization"]}, {"required_skills": [_jd_req("SQL")], "preferred_skills": [_jd_req("Tableau", cat="preferred")]}, 0.80, 0.90),
        # 9. Strong Unmapped Tech
        ({"skills": ["CustomInternalFramework", "Go"]}, {"required_skills": [_jd_req("CustomInternalFramework"), _jd_req("Go")], "preferred_skills": []}, 1.0, 1.0),
        # 10. Mixed Software (75/25 weighting: 1/2 req=0.5, 1/1 pref=1.0 -> 0.625)
        ({"skills": ["Python", "Docker"]}, {"required_skills": [_jd_req("Python"), _jd_req("Java")], "preferred_skills": [_jd_req("Docker", cat="preferred")]}, 0.62, 0.63),
    ]
    for idx, (cand, jd_partial, lo, hi) in enumerate(pairs):
        jd = {
            "job_id": f"eval_{idx}",
            "job_title": f"Role {idx}",
            "unclassified_skills": [],
            "alternative_requirement_groups": jd_partial.get("alternative_requirement_groups", []),
            **jd_partial,
        }
        res = match_resume_to_job(cand, jd, matcher=unit_matcher)
        assert validate_match_result(res) == []
        score = res["overall_skill_compatibility"]
        assert score is not None and lo <= score <= hi, f"Pair {idx}: got {score}, expected [{lo}, {hi}]"
        # JSON serializable
        json.loads(json.dumps(res))


def test_real_engine_end_to_end_and_backward_compatibility() -> None:
    jd = parse_job_description(
        "Backend Python Developer\nRequired:\n- Python and SQL.\nPreferred:\n- Docker.",
        job_id="real_jd_1",
    )
    cand = {"candidate_id": "real_c1", "skills": [{"skill": "Python"}, {"skill": "SQL"}]}
    res = match_resume_to_job(cand, jd)
    assert validate_match_result(res) == []
    assert res["required_coverage"] == 1.0
    assert res["preferred_coverage"] == 0.0
    assert res["overall_skill_compatibility"] == 0.75

    # Backward compatibility with occupation-based pipeline
    from AI.Pipeline import Road2HirePipeline, process_resume
    assert hasattr(Road2HirePipeline, "run")
    assert callable(process_resume)


def test_compatibility_score_preferred_only_and_empty_requirements() -> None:
    from AI.Job_Matching import match_resume_to_job

    cand = {"candidate_id": "c_edge", "skills": [{"skill": "Docker"}]}
    # Preferred-only requirements -> emits explicit warning
    jd_pref_only = {
        "job_title": "Data Analyst",
        "required_skills": [],
        "preferred_skills": [{"normalized_name": "Docker", "esco_skill_uri": None}],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    res_pref = match_resume_to_job(cand, jd_pref_only)
    assert res_pref["required_coverage"] is None
    assert res_pref["preferred_coverage"] == 1.0
    assert res_pref["overall_skill_compatibility"] == 1.0
    assert any("preferred skills only" in w.casefold() for w in res_pref["matching_warnings"])

    # Empty requirements -> overall_skill_compatibility is None (unavailable), not 1.0
    jd_empty = {
        "job_title": "Data Analyst",
        "required_skills": [],
        "preferred_skills": [],
        "unclassified_skills": [],
        "alternative_requirement_groups": [],
    }
    res_empty = match_resume_to_job(cand, jd_empty)
    assert res_empty["required_coverage"] is None
    assert res_empty["preferred_coverage"] is None
    assert res_empty["overall_skill_compatibility"] is None
