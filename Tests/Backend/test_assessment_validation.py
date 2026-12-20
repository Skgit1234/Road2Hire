from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from Models.pipeline_run import PipelineRun
from Models.resume import Resume
from Services import assessment_service
from Services.assessment_service import AssessmentProcessingError
from Services.assessment_validation import validate_job_assessment_output


def _valid_jd(*, extraction_status="completed", warnings=None):
    return {
        "schema_version": "1.0.0",
        "job_id": None,
        "job_title": "Data Engineer",
        "domain": "data_science_analytics",
        "seniority": "entry",
        "required_skills": [],
        "preferred_skills": [],
        "unclassified_skills": [],
        "experience_requirements": {"min_years": None, "max_years": None},
        "education_requirements": {
            "minimum_level": None,
            "fields_of_study": [],
            "is_required": None,
        },
        "certifications": [],
        "responsibilities": [],
        "alternative_requirement_groups": [],
        "extraction_status": extraction_status,
        "extraction_warnings": list(warnings or []),
    }


def _valid_skill_gap():
    return {
        "schema_version": "1.0.0",
        "analysis_mode": "job_description_hybrid_matching",
        "candidate_id": None,
        "job_id": None,
        "job_title": "Data Engineer",
        "required_coverage": None,
        "preferred_coverage": None,
        "overall_skill_compatibility": None,
        "matched_skills": [],
        "partial_matches": [],
        "missing_required_skills": [],
        "missing_preferred_skills": [],
        "unclassified_skill_matches": [],
        "alternative_group_results": [],
        "matching_summary": {},
        "matching_warnings": [],
    }


def _valid_output(*, status="success", extraction_status="completed", warnings=None):
    return {
        "schema_version": "2.0.0",
        "pipeline_version": "2.0.0",
        "analysis_mode": "job_description",
        "status": status,
        "candidate_profile": {"skills": [], "work_experience": []},
        "job_requirements": _valid_jd(
            extraction_status=extraction_status,
            warnings=warnings,
        ),
        "skill_gap": _valid_skill_gap(),
        "features": {
            "feature_names": [],
            "features": {},
            "feature_vector": [],
            "missing_feature_flags": {},
            "extraction_warnings": [],
        },
        "readiness_prediction": {
            "enabled": False,
            "experimental": True,
            "production_active": False,
            "status": "disabled_by_default",
            "predicted_class": None,
            "class_probabilities": {},
        },
        "ood_diagnostics": None,
        "shap_explanation": None,
        "knowledge_graph": {"nodes": [], "edges": [], "summary": {"node_count": 0, "edge_count": 0}},
        "learning_roadmap": {"mode": "job_description_roadmap", "stages": []},
        "warnings": list(warnings or []),
        "limitations": ["Skill compatibility is heuristic."],
        "timings": {"total_sec": 0.0},
    }


def _error_output():
    return {
        "schema_version": "2.0.0",
        "pipeline_version": "2.0.0",
        "analysis_mode": "job_description",
        "status": "error",
        "error": {
            "error_code": "INVALID_JOB_DESCRIPTION",
            "message": "Job description is empty or invalid.",
        },
        "candidate_profile": {},
        "job_requirements": _valid_jd(extraction_status="invalid_input"),
        "warnings": [],
        "limitations": ["Skill compatibility is heuristic."],
    }


def test_valid_successful_assessment_output_is_accepted():
    assert validate_job_assessment_output(_valid_output()) == []


def test_nullable_diagnostics_and_disabled_readiness_are_accepted():
    output = _valid_output()
    output["ood_diagnostics"] = None
    output["shap_explanation"] = None
    output["readiness_prediction"].update(
        enabled=False,
        predicted_class=None,
        class_probabilities={},
    )

    assert validate_job_assessment_output(output) == []


def test_partial_jd_extraction_with_warnings_is_accepted():
    output = _valid_output(
        status="success_with_warnings",
        extraction_status="partial",
        warnings=["Some requirements could not be extracted."],
    )

    assert validate_job_assessment_output(output) == []


def test_explicit_pipeline_error_output_uses_error_shape():
    assert validate_job_assessment_output(_error_output()) == []


@pytest.mark.parametrize(
    "mutation",
    [
        lambda output: output.pop("candidate_profile"),
        lambda output: output.pop("learning_roadmap"),
        lambda output: output.pop("ood_diagnostics"),
    ],
)
def test_missing_success_fields_are_rejected(mutation):
    output = _valid_output()
    mutation(output)

    assert validate_job_assessment_output(output)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda output: output.pop("status"),
        lambda output: output.update(status="unexpected"),
    ],
)
def test_missing_or_unexpected_status_is_rejected(mutation):
    output = _valid_output()
    mutation(output)

    assert validate_job_assessment_output(output)


def test_non_job_assessment_mode_is_rejected():
    output = _valid_output()
    output["analysis_mode"] = "resume_only"

    assert validate_job_assessment_output(output)


def test_incorrect_nested_types_are_rejected():
    output = _valid_output()
    output["candidate_profile"] = []
    output["readiness_prediction"]["class_probabilities"] = "not-an-object"
    output["warnings"] = "not-a-list"
    output["ood_diagnostics"] = {"ood_reasons": 3}
    output["shap_explanation"] = {"top_positive_factors": 5}
    output["learning_roadmap"]["stages"] = [{"learning_items": 2}]

    errors = validate_job_assessment_output(output)

    assert errors
    assert all("Data Engineer" not in error for error in errors)
    assert any("ood_diagnostics.ood_reasons" in error for error in errors)
    assert any("shap_explanation.top_positive_factors" in error for error in errors)


@pytest.mark.parametrize(
    "factors",
    [
        [{"feature": "experience_years", "value": 3.0, "shap_value": 0.25}],
        [["experience_years", -0.25]],
    ],
)
def test_valid_shap_factor_structures_are_accepted(factors):
    output = _valid_output()
    output["shap_explanation"] = {
        "top_positive_factors": factors,
        "top_negative_factors": [],
    }

    assert validate_job_assessment_output(output) == []


@pytest.mark.parametrize(
    "factor",
    [
        {"feature": "experience_years", "shap_value": "not-numeric"},
        {"feature": 42, "shap_value": 0.2},
        {"feature": "experience_years", "shap_value": float("nan")},
        {"feature": "experience_years", "shap_value": float("inf")},
        ["experience_years"],
        ["experience_years", {}],
        0.2,
    ],
)
def test_malformed_shap_factor_entries_are_rejected(factor):
    output = _valid_output()
    output["shap_explanation"] = {"top_positive_factors": [factor]}

    assert validate_job_assessment_output(output)


def test_invalid_job_requirements_are_rejected():
    output = _valid_output()
    output["job_requirements"] = {"domain": "not-a-supported-domain"}

    assert validate_job_assessment_output(output)


def test_invalid_skill_gap_is_rejected():
    output = _valid_output()
    output["skill_gap"]["required_coverage"] = 1.5

    assert validate_job_assessment_output(output)


def _db_with_resume(fake_session, test_user):
    resume = Resume(
        id=7,
        user_id=test_user.id,
        original_name="resume.pdf",
        stored_name="test-resume.pdf",
        file_path="stored/resume.pdf",
        uploaded_at=datetime.now(timezone.utc),
    )
    return fake_session({Resume: [resume]}), resume


class _FakePDFPath:
    suffix = ".pdf"

    def is_file(self):
        return True

    def stat(self):
        return SimpleNamespace(st_size=1)


def _patch_assessment_inputs(monkeypatch, output):
    resume_path = _FakePDFPath()
    monkeypatch.setattr(assessment_service, "get_resume_file_path", lambda _path: resume_path)
    monkeypatch.setattr(assessment_service, "analyze_resume_for_job", lambda **_kwargs: dict(output))


@pytest.mark.parametrize("status", ["success", "success_with_warnings"])
def test_run_job_assessment_persists_valid_output_as_completed(
    monkeypatch,
    fake_session,
    test_user,
    status,
):
    db, resume = _db_with_resume(fake_session, test_user)
    _patch_assessment_inputs(monkeypatch, _valid_output(status=status))

    run = assessment_service.run_job_assessment(db, test_user, resume.id, "Data Engineer role")

    assert run.status == "completed"
    assert run.canonical_output["analysis_mode"] == "job_description"
    assert run.canonical_output["job_description"] == "Data Engineer role"


@pytest.mark.parametrize("status", [None, "unexpected"])
def test_missing_or_unexpected_pipeline_status_cannot_complete_run(
    monkeypatch,
    fake_session,
    test_user,
    status,
):
    db, resume = _db_with_resume(fake_session, test_user)
    output = _valid_output()
    if status is None:
        output.pop("status")
    else:
        output["status"] = status
    _patch_assessment_inputs(monkeypatch, output)

    with pytest.raises(AssessmentProcessingError):
        assessment_service.run_job_assessment(db, test_user, resume.id, "Data Engineer role")

    assert db.rows[PipelineRun][0].status == "failed"


def test_run_job_assessment_keeps_explicit_pipeline_error_failed(
    monkeypatch,
    fake_session,
    test_user,
):
    db, resume = _db_with_resume(fake_session, test_user)
    _patch_assessment_inputs(monkeypatch, _error_output())

    run = assessment_service.run_job_assessment(db, test_user, resume.id, " ")

    assert run.status == "failed"
    assert run.error_code == "INVALID_JOB_DESCRIPTION"
    assert run.canonical_output["status"] == "error"


def test_malformed_success_output_is_not_persisted_as_completed(
    monkeypatch,
    fake_session,
    test_user,
):
    db, resume = _db_with_resume(fake_session, test_user)
    malformed_output = _valid_output()
    malformed_output.pop("skill_gap")
    _patch_assessment_inputs(monkeypatch, malformed_output)

    with pytest.raises(AssessmentProcessingError):
        assessment_service.run_job_assessment(db, test_user, resume.id, "Data Engineer role")

    assert db.rows[PipelineRun][0].status == "failed"


def test_pipeline_exception_is_recorded_as_failed(
    monkeypatch,
    fake_session,
    test_user,
):
    db, resume = _db_with_resume(fake_session, test_user)
    monkeypatch.setattr(
        assessment_service,
        "get_resume_file_path",
        lambda _path: _FakePDFPath(),
    )
    monkeypatch.setattr(
        assessment_service,
        "analyze_resume_for_job",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("private pipeline detail")),
    )

    with pytest.raises(AssessmentProcessingError):
        assessment_service.run_job_assessment(db, test_user, resume.id, "Engineer")

    run = db.rows[PipelineRun][0]
    assert run.status == "failed"
    assert run.error_code == "ASSESSMENT_PROCESSING_ERROR"
    assert db.rollback_count == 1


def test_json_serialization_failure_is_recorded_as_failed(
    monkeypatch,
    fake_session,
    test_user,
):
    db, resume = _db_with_resume(fake_session, test_user)
    output = _valid_output()
    output["features"]["non_finite"] = float("nan")
    _patch_assessment_inputs(monkeypatch, output)

    with pytest.raises(AssessmentProcessingError):
        assessment_service.run_job_assessment(db, test_user, resume.id, "Engineer")

    run = db.rows[PipelineRun][0]
    assert run.status == "failed"
    assert run.error_code == "ASSESSMENT_PROCESSING_ERROR"
    assert db.rollback_count == 1


def _sqlite_resume_for_assessment(sqlite_session, test_user, tmp_path):
    sqlite_session.add(test_user)
    sqlite_session.commit()
    resume_path = tmp_path / "assessment-resume.pdf"
    resume_path.write_bytes(b"%PDF-test")
    resume = Resume(
        user_id=test_user.id,
        original_name="assessment-resume.pdf",
        stored_name="assessment-resume.pdf",
        file_path=str(resume_path),
    )
    sqlite_session.add(resume)
    sqlite_session.commit()
    return resume, resume_path


def test_initial_assessment_database_failure_rolls_back_without_partial_run(
    monkeypatch,
    sqlite_session,
    test_user,
    tmp_path,
):
    resume, resume_path = _sqlite_resume_for_assessment(sqlite_session, test_user, tmp_path)
    monkeypatch.setattr(assessment_service, "get_resume_file_path", lambda _path: resume_path)
    monkeypatch.setattr(
        assessment_service,
        "analyze_resume_for_job",
        lambda **_kwargs: pytest.fail("pipeline must not run after initial commit failure"),
    )
    rollback_calls = []
    original_rollback = sqlite_session.rollback

    def fail_commit():
        raise SQLAlchemyError("private assessment database detail")

    def track_rollback():
        rollback_calls.append(True)
        original_rollback()

    monkeypatch.setattr(sqlite_session, "commit", fail_commit)
    monkeypatch.setattr(sqlite_session, "rollback", track_rollback)

    with pytest.raises(AssessmentProcessingError, match="Could not create assessment"):
        assessment_service.run_job_assessment(
            sqlite_session,
            test_user,
            resume.id,
            "Engineer",
        )

    assert rollback_calls == [True]
    assert sqlite_session.query(PipelineRun).count() == 0


def test_completion_commit_failure_rolls_back_and_persists_failed_status(
    monkeypatch,
    sqlite_session,
    test_user,
    tmp_path,
):
    resume, resume_path = _sqlite_resume_for_assessment(sqlite_session, test_user, tmp_path)
    monkeypatch.setattr(assessment_service, "get_resume_file_path", lambda _path: resume_path)
    monkeypatch.setattr(
        assessment_service,
        "analyze_resume_for_job",
        lambda **_kwargs: _valid_output(),
    )
    original_commit = sqlite_session.commit
    original_rollback = sqlite_session.rollback
    commit_calls = []
    rollback_calls = []

    def fail_completion_once():
        commit_calls.append(True)
        if len(commit_calls) == 3:
            raise SQLAlchemyError("private final commit detail")
        original_commit()

    def track_rollback():
        rollback_calls.append(True)
        original_rollback()

    monkeypatch.setattr(sqlite_session, "commit", fail_completion_once)
    monkeypatch.setattr(sqlite_session, "rollback", track_rollback)

    with pytest.raises(AssessmentProcessingError):
        assessment_service.run_job_assessment(
            sqlite_session,
            test_user,
            resume.id,
            "Engineer",
        )

    persisted_run = sqlite_session.query(PipelineRun).one()
    assert persisted_run.status == "failed"
    assert persisted_run.error_code == "ASSESSMENT_PROCESSING_ERROR"
    assert len(commit_calls) == 4
    assert rollback_calls == [True]
