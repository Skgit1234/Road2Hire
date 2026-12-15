"""End-to-end tests for Phase 10 Unified Job-Specific Pipeline (analyze_resume_for_job)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import pytest

from AI.Job_Matching import HybridJobMatcher
from AI.Pipeline import (
    JOB_PIPELINE_SCHEMA_VERSION,
    ResumeValidationError,
    Road2HirePipeline,
    analyze_resume_for_job,
    process_resume,
)
from AI.Readiness_Model.phase8_optimizer import DEFAULT_PHASE8_EXPORT_DIR


@pytest.fixture()
def stub_matcher() -> HybridJobMatcher:
    return HybridJobMatcher(graph=SimpleNamespace(graph=nx.DiGraph()), embedder=lambda ls: {})


def test_strong_partial_major_gap_and_same_resume_different_jds(stub_matcher: HybridJobMatcher) -> None:
    cand = {
        "candidate_id": "p10_c1",
        "skills": [{"skill": "Python"}, {"skill": "SQL"}, {"skill": "Docker"}],
        "work_experience": [{"title": "Software Engineer", "dates": "Jan 2022 - Dec 2025"}],
        "education_level": "Bachelor's",
        "seniority": "mid",
    }
    jd_be = "Backend Python Engineer\nRequired Skills: Python, SQL.\nPreferred Skills: Docker.\n2-4 years of experience."
    jd_cloud = "Cloud DevOps Engineer\nRequired Skills: Kubernetes, Terraform, AWS.\nPreferred Skills: Go.\n4-6 years of experience."

    r_strong = analyze_resume_for_job(cand, jd_be, job_id="j_be", matcher=stub_matcher)
    assert r_strong["schema_version"] == JOB_PIPELINE_SCHEMA_VERSION
    assert r_strong["analysis_mode"] == "job_description"
    assert r_strong["skill_gap"]["overall_skill_compatibility"] == 1.0
    assert r_strong["readiness_prediction"]["status"] == "disabled_by_default"
    assert r_strong["readiness_prediction"]["enabled"] is False
    assert r_strong["knowledge_graph"]["summary"]["node_count"] >= 2
    json.loads(json.dumps(r_strong))

    r_gap = analyze_resume_for_job(cand, jd_cloud, job_id="j_cloud", matcher=stub_matcher)
    assert r_gap["skill_gap"]["overall_skill_compatibility"] == 0.0
    assert len(r_gap["learning_roadmap"]["stages"][0]["items"]) >= 3
    assert r_strong["learning_roadmap"]["stages"][0]["items"][0]["skill_name"] != r_gap["learning_roadmap"]["stages"][0]["items"][0]["skill_name"]


def test_missing_experience_education_and_invalid_inputs(tmp_path: Path, stub_matcher: HybridJobMatcher) -> None:
    cand_sparse = {"candidate_id": "p10_sparse", "skills": [{"skill": "Python"}]}
    r_sparse = analyze_resume_for_job(
        cand_sparse,
        "Python Developer\nRequired Skills: Python, SQL.\n3+ years of experience.\nBachelor's degree required.",
        matcher=stub_matcher,
    )
    assert r_sparse["features"]["features"]["experience_years"] is None
    assert r_sparse["features"]["features"]["education_match"] is None

    # Empty / invalid JD
    r_empty_jd = analyze_resume_for_job(cand_sparse, "   ", matcher=stub_matcher)
    assert r_empty_jd["status"] == "error"
    assert r_empty_jd["error"]["error_code"] == "INVALID_JOB_DESCRIPTION"

    # Invalid / missing / non-PDF / 0-byte resume paths
    with pytest.raises(ResumeValidationError):
        analyze_resume_for_job(tmp_path / "missing.pdf", "Required: Python")

    txt_file = tmp_path / "resume.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ResumeValidationError):
        analyze_resume_for_job(txt_file, "Required: Python")

    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(b"")
    with pytest.raises(ResumeValidationError):
        analyze_resume_for_job(empty_pdf, "Required: Python")


def test_experimental_opt_in_missing_artifacts_and_ood_abstention(tmp_path: Path, stub_matcher: HybridJobMatcher) -> None:
    cand = {
        "candidate_id": "p10_ood",
        "skills": [{"skill": "Python"}, {"skill": "SQL"}],
        "experience_duration_years": 45.0,
    }
    jd = "Backend Engineer\nRequired Skills: Python, SQL.\n3+ years of experience."

    # 1. Missing model artifact -> graceful artifact_missing, roadmap still produced
    r_missing = analyze_resume_for_job(
        cand,
        jd,
        enable_experimental_readiness=True,
        model_dir=tmp_path / "missing_model",
        matcher=stub_matcher,
    )
    assert r_missing["readiness_prediction"]["status"] == "artifact_missing"
    assert r_missing["learning_roadmap"]["total_stages"] >= 1

    # 2. If Phase 8 local model exists, test opt-in + OOD abstention + SHAP consistency
    if (DEFAULT_PHASE8_EXPORT_DIR / "model.joblib").exists():
        r_ood = analyze_resume_for_job(
            cand,
            jd,
            enable_experimental_readiness=True,
            model_dir=DEFAULT_PHASE8_EXPORT_DIR,
            matcher=stub_matcher,
        )
        assert r_ood["readiness_prediction"]["experimental"] is True
        assert r_ood["readiness_prediction"]["production_active"] is False
        assert r_ood["readiness_prediction"]["should_abstain"] is True
        assert r_ood["readiness_prediction"]["status"] == "ood_abstain"
        assert r_ood["shap_explanation"]["additivity_check"]["verified"] is True
        assert "[ABSTAINED / LOW RELIABILITY]" in r_ood["shap_explanation"]["human_readable_summary"]


def test_pdf_extraction_hook_and_occupation_backward_compatibility(tmp_path: Path, stub_matcher: HybridJobMatcher) -> None:
    fake_pdf = tmp_path / "sample.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%synthetic\n")

    class _FakePipe:
        class _Model:
            def predict(self, path):
                return {
                    "status": "success",
                    "candidate_profile": {
                        "candidate_id": "pdf_cand_1",
                        "experience": [{"title": "Software Engineer", "dates": "Jan 2023 - Dec 2025"}],
                        "total_experience_years": 3.0,
                        "education_level": "Bachelor's",
                        "seniority": "mid",
                    },
                    "esco_mapped_skills": [{"skill": "Python"}, {"skill": "SQL"}],
                }
        model = _Model()

    res = analyze_resume_for_job(
        fake_pdf,
        "Backend Engineer\nRequired Skills: Python, SQL.\n2+ years of experience.",
        pipeline=_FakePipe(),  # type: ignore[arg-type]
        matcher=stub_matcher,
    )
    assert res["skill_gap"]["required_coverage"] == 1.0
    assert callable(process_resume)
    assert hasattr(Road2HirePipeline, "run")
