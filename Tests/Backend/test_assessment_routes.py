from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError

from Api import assessments as assessments_api
from Api.profile import get_current_user
from Core.database import get_db
from Main import app
from Models import PipelineRun, Resume, User
from Services.assessment_service import AssessmentProcessingError


def _create_user(db, email):
    user = User(name=email.split("@")[0], email=email, password_hash="unused")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _insert_run(db, user, run_id, status):
    resume = Resume(
        user_id=user.id,
        original_name=f"resume-{run_id}.pdf",
        stored_name=f"stored-{run_id}.pdf",
        file_path=f"/unused/resume-{run_id}.pdf",
    )
    db.add(resume)
    db.commit()
    db.refresh(resume)

    run = PipelineRun(
        id=run_id,
        user_id=user.id,
        resume_id=resume.id,
        selection_mode="explicit",
        status=status,
        pipeline_version="2.0.0",
        schema_version="2.0.0",
        canonical_output={"analysis_mode": "job_description", "status": status},
        error_code="ASSESSMENT_FAILED" if status == "failed" else None,
        error_stage="ai_pipeline" if status == "failed" else None,
        error_message="Assessment failed." if status == "failed" else None,
        completed_at=datetime.now(timezone.utc) if status in {"completed", "failed"} else None,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/assessments", {"resume_id": 1, "job_description": "Engineer role"}),
        ("get", "/assessments", None),
        ("get", "/assessments/1", None),
    ],
    ids=("create", "history", "detail"),
)
def test_assessment_routes_require_authentication(api_client, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    response = getattr(api_client, method)(path, **kwargs)

    assert response.status_code == 401


def test_authenticated_assessment_creation_uses_service_mock(
    api_client,
    sqlite_session,
    auth_headers,
    monkeypatch,
):
    user = _create_user(sqlite_session, "assessment-create@example.test")
    created_at = datetime.now(timezone.utc)
    service_result = SimpleNamespace(
        id=20,
        user_id=user.id,
        resume_id=8,
        status="completed",
        pipeline_version="2.0.0",
        schema_version="2.0.0",
        canonical_output={"analysis_mode": "job_description", "status": "success"},
        error_code=None,
        error_stage=None,
        error_message=None,
        created_at=created_at,
        completed_at=created_at,
    )
    calls = []

    def fake_run_job_assessment(**kwargs):
        calls.append(kwargs)
        return service_result

    monkeypatch.setattr(assessments_api, "run_job_assessment", fake_run_job_assessment)
    response = api_client.post(
        "/assessments",
        headers=auth_headers(user.email),
        json={"resume_id": 8, "job_description": "  Data Engineer role  "},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "completed"
    assert response.json()["canonical_output"]["status"] == "success"
    assert calls == [
        {
            "db": sqlite_session,
            "user": user,
            "resume_id": 8,
            "job_description": "Data Engineer role",
        }
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"resume_id": 0, "job_description": "Engineer"},
        {"resume_id": 1, "job_description": "   "},
        {"resume_id": 1},
    ],
    ids=("non-positive-resume-id", "blank-job-description", "missing-job-description"),
)
def test_assessment_creation_rejects_invalid_payloads(
    api_client,
    sqlite_session,
    auth_headers,
    monkeypatch,
    payload,
):
    user = _create_user(sqlite_session, "invalid-assessment@example.test")
    monkeypatch.setattr(
        assessments_api,
        "run_job_assessment",
        lambda **_kwargs: pytest.fail("invalid request must not reach assessment service"),
    )

    response = api_client.post(
        "/assessments",
        headers=auth_headers(user.email),
        json=payload,
    )

    assert response.status_code == 422


def test_assessment_detail_rejects_invalid_and_missing_ids(
    api_client,
    sqlite_session,
    auth_headers,
):
    user = _create_user(sqlite_session, "assessment-id@example.test")
    headers = auth_headers(user.email)

    malformed_id = api_client.get("/assessments/not-an-integer", headers=headers)
    missing_id = api_client.get("/assessments/-1", headers=headers)

    assert malformed_id.status_code == 422
    assert missing_id.status_code == 404


def test_assessment_detail_hides_another_users_run(
    api_client,
    sqlite_session,
    auth_headers,
):
    owner = _create_user(sqlite_session, "assessment-owner@example.test")
    requester = _create_user(sqlite_session, "assessment-requester@example.test")
    foreign_run = _insert_run(sqlite_session, owner, 81, "completed")

    response = api_client.get(
        f"/assessments/{foreign_run.id}",
        headers=auth_headers(requester.email),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Assessment not found."}


@pytest.mark.parametrize("run_status", ["completed", "failed"])
def test_assessment_detail_returns_owned_completed_and_failed_runs(
    api_client,
    sqlite_session,
    auth_headers,
    run_status,
):
    user = _create_user(sqlite_session, f"assessment-{run_status}@example.test")
    run = _insert_run(sqlite_session, user, 90 if run_status == "completed" else 91, run_status)

    response = api_client.get(
        f"/assessments/{run.id}",
        headers=auth_headers(user.email),
    )

    assert response.status_code == 200
    assert response.json()["id"] == run.id
    assert response.json()["status"] == run_status


def test_assessment_history_contains_only_authenticated_users_runs(
    api_client,
    sqlite_session,
    auth_headers,
):
    user = _create_user(sqlite_session, "assessment-history@example.test")
    other_user = _create_user(sqlite_session, "other-assessment-history@example.test")
    own_run = _insert_run(sqlite_session, user, 101, "completed")
    _insert_run(sqlite_session, other_user, 102, "failed")

    response = api_client.get("/assessments", headers=auth_headers(user.email))

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert [item["id"] for item in response.json()["assessments"]] == [own_run.id]


def test_assessment_route_maps_service_failure_to_500(
    api_client,
    sqlite_session,
    auth_headers,
    monkeypatch,
):
    user = _create_user(sqlite_session, "assessment-service-error@example.test")

    def fail_service(**_kwargs):
        raise AssessmentProcessingError("Assessment processing failed.")

    monkeypatch.setattr(assessments_api, "run_job_assessment", fail_service)
    response = api_client.post(
        "/assessments",
        headers=auth_headers(user.email),
        json={"resume_id": 10, "job_description": "Engineer role"},
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "Assessment processing failed."}


def test_assessment_history_database_failure_rolls_back_and_returns_generic_500(
    api_client,
    auth_headers,
):
    user = User(
        id=700,
        name="Database Failure",
        email="assessment-db-failure@example.test",
        password_hash="unused",
    )

    class FailedDatabase:
        rollback_count = 0

        def query(self, *_args, **_kwargs):
            raise SQLAlchemyError("sensitive database detail")

        def rollback(self):
            self.rollback_count += 1

    db = FailedDatabase()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db

    response = api_client.get("/assessments")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve assessment history."}
    assert "sensitive database detail" not in response.text
    assert db.rollback_count == 1
