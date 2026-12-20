import threading
import time

import pytest
from fastapi import HTTPException

from AI.RAG.rag_schema import build_canonical_rag_response
from Models.pipeline_run import PipelineRun
from Models.user import User
from Schemas.assistant import AssistantMessageRequest
from Services import assistant_service


def _valid_assessment_output(label):
    return {
        "schema_version": "2.0.0",
        "pipeline_version": "2.0.0",
        "analysis_mode": "job_description",
        "status": "success",
        "candidate_profile": {"skills": []},
        "job_requirements": {
            "schema_version": "1.0.0",
            "job_id": None,
            "job_title": label,
            "domain": "other",
            "seniority": "unspecified",
            "required_skills": [],
            "preferred_skills": [],
            "unclassified_skills": [],
            "experience_requirements": {},
            "education_requirements": {"fields_of_study": []},
            "certifications": [],
            "responsibilities": [],
            "alternative_requirement_groups": [],
            "extraction_status": "completed",
            "extraction_warnings": [],
        },
        "skill_gap": {
            "schema_version": "1.0.0",
            "analysis_mode": "job_description_hybrid_matching",
            "candidate_id": None,
            "job_id": None,
            "job_title": label,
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
        },
        "features": {},
        "readiness_prediction": {
            "enabled": False,
            "predicted_class": None,
            "class_probabilities": {},
        },
        "ood_diagnostics": None,
        "shap_explanation": None,
        "knowledge_graph": {},
        "learning_roadmap": {"stages": []},
        "warnings": [],
        "limitations": [],
        "timings": {},
    }


class ObservedLock:
    def __init__(self, condition, state):
        self._lock = threading.Lock()
        self._condition = condition
        self._state = state

    def acquire(self, blocking=True, timeout=-1):
        if threading.current_thread().name == "cleanup-worker":
            with self._condition:
                self._state["cleanup_waiting_for_session"] = True
                self._condition.notify_all()
        return self._lock.acquire(blocking, timeout)

    def release(self):
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.release()


class GatedLock:
    def __init__(self, request_waiting, allow_request_lock):
        self._lock = threading.Lock()
        self._request_waiting = request_waiting
        self._allow_request_lock = allow_request_lock

    def acquire(self, blocking=True, timeout=-1):
        if threading.current_thread().name == "queued-request":
            self._request_waiting.set()
            if not self._allow_request_lock.wait(timeout=2):
                return False
        return self._lock.acquire(blocking, timeout)

    def release(self):
        self._lock.release()

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError("Timed out waiting to acquire the test session lock.")
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.release()


class FakeRAG:
    def __init__(self):
        self.start_calls = []
        self.assessment_calls = []
        self.ask_calls = []
        self.close_calls = []

    def start_session(self, *, assessment=None):
        self.start_calls.append(assessment)
        return f"assistant-session-{len(self.start_calls)}"

    def set_assessment(self, session_id, assessment):
        self.assessment_calls.append((session_id, assessment))
        return assessment

    def ask(self, message, *, session_id):
        self.ask_calls.append((message, session_id))
        return build_canonical_rag_response(
            status="success",
            session_id=session_id,
            intent="general_career",
            answer="Test response.",
            used_assessment_context=False,
        )

    def close_session(self, session_id):
        self.close_calls.append(session_id)
        return True


@pytest.fixture(autouse=True)
def isolated_assistant_sessions():
    with assistant_service._sessions_lock:
        assistant_service._sessions.clear()
    yield
    with assistant_service._sessions_lock:
        assistant_service._sessions.clear()


@pytest.fixture
def fake_rag(monkeypatch):
    rag = FakeRAG()
    monkeypatch.setattr(assistant_service, "get_rag_pipeline", lambda: rag)
    return rag


def _pipeline_run(run_id, user_id, *, status="completed", canonical_output=None):
    return PipelineRun(
        id=run_id,
        user_id=user_id,
        resume_id=run_id + 100,
        status=status,
        selection_mode="explicit",
        canonical_output=canonical_output,
    )


def test_expired_session_is_closed_and_rejected(fake_rag, fake_session, test_user):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    session.last_active = time.monotonic() - assistant_service.SESSION_TTL_SECONDS - 1

    assistant_service._cleanup_expired_sessions(fake_rag)

    assert session_id not in assistant_service._sessions
    assert fake_rag.close_calls == [session_id]

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Follow up", session_id=session_id),
            test_user,
            fake_session(),
        )

    assert error.value.status_code == 404
    assert fake_rag.close_calls == [session_id]
    assert fake_rag.ask_calls == []


def test_assessment_switch_keeps_session_and_updates_context(
    fake_rag,
    fake_session,
    test_user,
):
    first_output = _valid_assessment_output("First role")
    second_output = _valid_assessment_output("Second role")
    first_run = _pipeline_run(11, test_user.id, canonical_output=first_output)
    second_run = _pipeline_run(12, test_user.id, canonical_output=second_output)
    db = fake_session({PipelineRun: [first_run, second_run]})

    first_response = assistant_service.send_message(
        AssistantMessageRequest(message="First question", pipeline_run_id=first_run.id),
        test_user,
        db,
    )
    session_id = first_response["session_id"]

    second_response = assistant_service.send_message(
        AssistantMessageRequest(
            message="Second question",
            session_id=session_id,
            pipeline_run_id=second_run.id,
        ),
        test_user,
        db,
    )

    assert second_response["session_id"] == session_id
    assert fake_rag.start_calls == [first_output]
    assert fake_rag.assessment_calls == [(session_id, second_output)]
    assert [call[1] for call in fake_rag.ask_calls] == [session_id, session_id]
    assert assistant_service._sessions[session_id].pipeline_run_id == second_run.id


def test_rag_session_start_failure_returns_503_without_registering_session(
    fake_rag,
    fake_session,
    test_user,
    monkeypatch,
):
    def fail_start(*, assessment=None):
        raise RuntimeError("private RAG initialization detail")

    monkeypatch.setattr(fake_rag, "start_session", fail_start)

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Start a chat"),
            test_user,
            fake_session(),
        )

    assert error.value.status_code == 503
    assert error.value.detail == "The career assistant is temporarily unavailable."
    assert assistant_service._sessions == {}
    assert fake_rag.ask_calls == []


def test_rag_assessment_switch_failure_preserves_previous_session_state(
    fake_rag,
    fake_session,
    test_user,
    monkeypatch,
):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    original_activity = time.monotonic() - 20
    session.last_active = original_activity
    output = _valid_assessment_output("Switch target")
    run = _pipeline_run(50, test_user.id, canonical_output=output)

    def fail_switch(_session_id, _assessment):
        raise RuntimeError("private RAG switching detail")

    monkeypatch.setattr(fake_rag, "set_assessment", fail_switch)

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(
                message="Switch assessment",
                session_id=session_id,
                pipeline_run_id=run.id,
            ),
            test_user,
            fake_session({PipelineRun: [run]}),
        )

    assert error.value.status_code == 503
    assert error.value.detail == "Could not update the assistant assessment context."
    assert session.pipeline_run_id is None
    assert session.last_active == original_activity
    assert fake_rag.ask_calls == []


def test_generation_failure_keeps_session_usable_and_refreshes_valid_activity(
    fake_rag,
    fake_session,
    test_user,
    monkeypatch,
):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    previous_activity = time.monotonic() - 20
    session.last_active = previous_activity
    original_ask = fake_rag.ask

    def fail_generation(_message, *, session_id):
        raise RuntimeError("private generation detail")

    monkeypatch.setattr(fake_rag, "ask", fail_generation)
    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="First request", session_id=session_id),
            test_user,
            fake_session(),
        )

    assert error.value.status_code == 503
    assert error.value.detail == "The career assistant could not generate a response."
    assert assistant_service._sessions[session_id] is session
    assert session.last_active > previous_activity

    monkeypatch.setattr(fake_rag, "ask", original_ask)
    response = assistant_service.send_message(
        AssistantMessageRequest(message="Retry", session_id=session_id),
        test_user,
        fake_session(),
    )
    assert response["session_id"] == session_id
    assert assistant_service._sessions[session_id] is session


@pytest.mark.parametrize("rag_response", [None, {"status": "success"}])
def test_invalid_rag_response_returns_502_and_keeps_session(
    fake_rag,
    fake_session,
    test_user,
    monkeypatch,
    rag_response,
):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    monkeypatch.setattr(
        fake_rag,
        "ask",
        lambda _message, *, session_id: rag_response,
    )

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Invalid response", session_id=session_id),
            test_user,
            fake_session(),
        )

    assert error.value.status_code == 502
    assert assistant_service._sessions[session_id] is session
    assert fake_rag.close_calls == []


def test_assistant_session_is_isolated_between_users(
    fake_rag,
    fake_session,
    test_user,
):
    session_id, _session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    other_user = User(id=test_user.id + 1, name="Other", email="other@example.test", password_hash="unused")

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Try another user's session", session_id=session_id),
            other_user,
            fake_session(),
        )

    assert error.value.status_code == 403
    assert error.value.detail == "You cannot access this assistant session."
    assert fake_rag.ask_calls == []
    assert fake_rag.assessment_calls == []


@pytest.mark.parametrize(
    ("runs", "requested_run_id", "expected_status"),
    [
        ([], 31, 404),
        ([(31, 2, "completed", {"private": "foreign"})], 31, 404),
        ([(32, 1, "running", {"partial": True})], 32, 404),
        ([(33, 1, "completed", None)], 33, 422),
        ([(34, 1, "completed", {})], 34, 422),
        ([(35, 1, "completed", ["not", "a", "dict"])], 35, 422),
    ],
)
def test_invalid_or_inaccessible_assessment_is_rejected_before_rag(
    fake_rag,
    fake_session,
    test_user,
    runs,
    requested_run_id,
    expected_status,
):
    db_runs = [
        _pipeline_run(run_id, owner_id, status=status, canonical_output=output)
        for run_id, owner_id, status, output in runs
    ]
    db = fake_session({PipelineRun: db_runs})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(
                message="Use this assessment",
                pipeline_run_id=requested_run_id,
            ),
            test_user,
            db,
        )

    assert error.value.status_code == expected_status
    assert "private" not in str(error.value.detail).casefold()
    assert fake_rag.start_calls == []
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_nonempty_malformed_assessment_output_is_rejected_before_rag(
    fake_rag,
    fake_session,
    test_user,
):
    malformed_output = {"unexpected": "shape"}
    run = _pipeline_run(41, test_user.id, canonical_output=malformed_output)
    db = fake_session({PipelineRun: [run]})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Use this assessment", pipeline_run_id=run.id),
            test_user,
            db,
        )

    assert error.value.status_code == 422
    assert fake_rag.start_calls == []
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_malformed_shap_is_rejected_before_new_rag_session_is_started(
    fake_rag,
    fake_session,
    test_user,
):
    malformed_output = _valid_assessment_output("Malformed SHAP")
    malformed_output["shap_explanation"] = {
        "top_positive_factors": [["experience_years", "not-numeric"]],
        "top_negative_factors": [],
    }
    run = _pipeline_run(44, test_user.id, canonical_output=malformed_output)
    db = fake_session({PipelineRun: [run]})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Use this assessment", pipeline_run_id=run.id),
            test_user,
            db,
        )

    assert error.value.status_code == 422
    assert fake_rag.start_calls == []
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_malformed_shap_is_rejected_before_existing_rag_session_update(
    fake_rag,
    fake_session,
    test_user,
):
    session_id, _session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    starts_before_request = len(fake_rag.start_calls)
    malformed_output = _valid_assessment_output("Malformed SHAP")
    malformed_output["shap_explanation"] = {
        "top_negative_factors": [{"feature": "experience_years", "shap_value": float("inf")}],
    }
    run = _pipeline_run(45, test_user.id, canonical_output=malformed_output)
    db = fake_session({PipelineRun: [run]})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(
                message="Switch assessment",
                session_id=session_id,
                pipeline_run_id=run.id,
            ),
            test_user,
            db,
        )

    assert error.value.status_code == 422
    assert len(fake_rag.start_calls) == starts_before_request
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_general_pipeline_output_is_rejected_as_assistant_assessment(
    fake_rag,
    fake_session,
    test_user,
):
    general_output = {
        "schema_version": "1.0.0",
        "metadata": {"status": "success"},
        "skills": {"extracted_skills": []},
    }
    run = _pipeline_run(42, test_user.id, canonical_output=general_output)
    db = fake_session({PipelineRun: [run]})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(message="Use this assessment", pipeline_run_id=run.id),
            test_user,
            db,
        )

    assert error.value.status_code == 422
    assert fake_rag.start_calls == []
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_malformed_assessment_switch_is_rejected_before_rag_update_or_ask(
    fake_rag,
    fake_session,
    test_user,
):
    session_id, _session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    malformed = _pipeline_run(
        43,
        test_user.id,
        canonical_output={"analysis_mode": "job_description", "status": "success"},
    )
    db = fake_session({PipelineRun: [malformed]})

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(
                message="Switch assessment",
                session_id=session_id,
                pipeline_run_id=malformed.id,
            ),
            test_user,
            db,
        )

    assert error.value.status_code == 422
    assert fake_rag.assessment_calls == []
    assert fake_rag.ask_calls == []


def test_cleanup_waits_for_active_session_and_rechecks_expiry(fake_rag, test_user, monkeypatch):
    condition = threading.Condition()
    state = {"active": False, "closed": False, "closed_while_active": False}
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    session.lock = ObservedLock(condition, state)
    active_started = threading.Event()
    finish_active = threading.Event()
    cleanup_done = threading.Event()
    original_close = fake_rag.close_session

    def mark_close(closed_session_id):
        with condition:
            state["closed"] = True
            state["closed_while_active"] = state["active"]
            condition.notify_all()
        original_close(closed_session_id)

    monkeypatch.setattr(fake_rag, "close_session", mark_close)
    session.last_active = time.monotonic() - assistant_service.SESSION_TTL_SECONDS - 1

    def active_request():
        with session.lock:
            with condition:
                state["active"] = True
                condition.notify_all()
            active_started.set()
            assert finish_active.wait(timeout=2)
            session.last_active = time.monotonic()
            with condition:
                state["active"] = False
                condition.notify_all()

    def cleanup():
        assistant_service._cleanup_expired_sessions(fake_rag)
        cleanup_done.set()

    active_thread = threading.Thread(target=active_request, name="active-worker")
    cleanup_thread = threading.Thread(target=cleanup, name="cleanup-worker")
    active_thread.start()
    assert active_started.wait(timeout=2)
    cleanup_thread.start()

    try:
        with condition:
            assert condition.wait_for(
                lambda: state.get("cleanup_waiting_for_session") or state["closed"],
                timeout=2,
            )
    finally:
        finish_active.set()
        active_thread.join(timeout=2)
        cleanup_thread.join(timeout=2)

    assert not active_thread.is_alive()
    assert not cleanup_thread.is_alive()
    assert cleanup_done.is_set()
    assert not state["closed_while_active"]
    assert not state["closed"]
    assert session_id in assistant_service._sessions
    assert fake_rag.close_calls == []


def test_queued_request_rejects_session_removed_before_lock_acquisition(
    fake_rag,
    fake_session,
    test_user,
):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    request_waiting = threading.Event()
    allow_request_lock = threading.Event()
    session.lock = GatedLock(request_waiting, allow_request_lock)
    outcome = {}
    db = fake_session()

    def queued_request():
        try:
            outcome["response"] = assistant_service.send_message(
                AssistantMessageRequest(message="Queued message", session_id=session_id),
                test_user,
                db,
            )
        except HTTPException as exc:
            outcome["error"] = exc

    request_thread = threading.Thread(target=queued_request, name="queued-request")
    request_thread.start()
    assert request_waiting.wait(timeout=2)

    session.last_active = time.monotonic() - assistant_service.SESSION_TTL_SECONDS - 1
    assistant_service._cleanup_expired_sessions(fake_rag)
    assert session_id not in assistant_service._sessions
    assert fake_rag.close_calls == [session_id]

    allow_request_lock.set()
    request_thread.join(timeout=2)

    assert not request_thread.is_alive()
    assert outcome.get("error") is not None
    assert outcome["error"].status_code == 404
    assert "response" not in outcome
    assert fake_rag.ask_calls == []


def test_invalid_assessment_does_not_refresh_activity_but_valid_request_does(
    fake_rag,
    fake_session,
    test_user,
):
    session_id, session = assistant_service._create_session(
        rag=fake_rag,
        user_id=test_user.id,
        assessment=None,
        pipeline_run_id=None,
    )
    original_last_active = time.monotonic() - 10
    session.last_active = original_last_active

    with pytest.raises(HTTPException) as error:
        assistant_service.send_message(
            AssistantMessageRequest(
                message="Use a missing assessment",
                session_id=session_id,
                pipeline_run_id=999,
            ),
            test_user,
            fake_session(),
        )

    last_active_after_invalid_request = session.last_active
    assistant_service.send_message(
        AssistantMessageRequest(message="A valid general request", session_id=session_id),
        test_user,
        fake_session(),
    )

    assert error.value.status_code == 404
    assert last_active_after_invalid_request == original_last_active
    assert session.last_active > last_active_after_invalid_request
    assert len(fake_rag.ask_calls) == 1
