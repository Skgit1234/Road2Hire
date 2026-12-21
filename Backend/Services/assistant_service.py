import logging
import threading
import time
from dataclasses import dataclass, field

from fastapi import HTTPException

from AI.RAG import get_rag_pipeline, validate_rag_response
from Models.pipeline_run import PipelineRun
from Models.user import User
from Schemas.assistant import AssistantMessageRequest
from Services.assessment_validation import (
    SUCCESSFUL_ASSESSMENT_STATUSES,
    validate_job_assessment_output,
)


logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS = 30 * 60

# Initial deployment uses one local LLM generation at a time.
_generation_semaphore = threading.BoundedSemaphore(1)

_sessions_lock = threading.Lock()


@dataclass
class AssistantSession:
    user_id: int
    pipeline_run_id: int | None = None
    last_active: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)


_sessions: dict[str, AssistantSession] = {}


def _get_assessment(db, run_id: int, user_id: int) -> dict:
    run = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.id == run_id,
            PipelineRun.user_id == user_id,
            PipelineRun.status == "completed",
        )
        .first()
    )

    if run is None:
        raise HTTPException(
            status_code=404,
            detail="Completed assessment not found.",
        )

    if (
        validate_job_assessment_output(run.canonical_output)
        or run.canonical_output.get("status") not in SUCCESSFUL_ASSESSMENT_STATUSES
    ):
        raise HTTPException(
            status_code=422,
            detail="The selected assessment has no usable analysis output.",
        )

    return run.canonical_output


def _cleanup_expired_sessions(rag) -> None:
    with _sessions_lock:
        candidates = [
            (session_id, session)
            for session_id, session in _sessions.items()
            if time.monotonic() - session.last_active > SESSION_TTL_SECONDS
        ]

    for session_id, candidate in candidates:
        # Do not hold the registry lock while waiting for an active request.
        with candidate.lock:
            with _sessions_lock:
                if _sessions.get(session_id) is not candidate:
                    continue

                if time.monotonic() - candidate.last_active <= SESSION_TTL_SECONDS:
                    continue

                _sessions.pop(session_id)

            # Close the corresponding RAG session.
            try:
                rag.close_session(session_id)
            except Exception:
                logger.warning("Could not close an expired RAG session.")


def _create_session(
    rag,
    user_id: int,
    assessment: dict | None,
    pipeline_run_id: int | None,
) -> tuple[str, AssistantSession]:

    session_id = rag.start_session(assessment=assessment)

    session = AssistantSession(
        user_id=user_id,
        pipeline_run_id=pipeline_run_id,
    )

    with _sessions_lock:
        _sessions[session_id] = session

    return session_id, session


def send_message(
    request: AssistantMessageRequest,
    user: User,
    db,
) -> dict:
    try:
        rag = get_rag_pipeline()
    except Exception:
        logger.exception("Could not initialize the RAG assistant pipeline.")
        raise HTTPException(
            status_code=503,
            detail="The career assistant is temporarily unavailable.",
        )

    _cleanup_expired_sessions(rag)

    session_id = request.session_id
    assessment = None

    # Create a new server-controlled session.
    if session_id is None:
        if request.pipeline_run_id is not None:
            assessment = _get_assessment(
                db,
                request.pipeline_run_id,
                user.id,
            )

        try:
            session_id, session = _create_session(
                rag=rag,
                user_id=user.id,
                assessment=assessment,
                pipeline_run_id=request.pipeline_run_id,
            )
        except HTTPException:
            raise
        except Exception:
            logger.exception("Could not create assistant session.")
            raise HTTPException(
                status_code=503,
                detail="The career assistant is temporarily unavailable.",
            )

    else:
        # Never pass an unverified client session ID to the RAG pipeline.
        with _sessions_lock:
            session = _sessions.get(session_id)

        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Assistant session not found or expired.",
            )

        if session.user_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You cannot access this assistant session.",
            )

    # Serialize messages within one session.
    with session.lock:
        # A cleanup pass may have removed this session after the lookup above,
        # while this request was waiting for the per-session lock.
        with _sessions_lock:
            if _sessions.get(session_id) is not session:
                raise HTTPException(
                    status_code=404,
                    detail="Assistant session not found or expired.",
                )

        # Attach a new assessment only when the client explicitly selects one.
        if (
            request.pipeline_run_id is not None
            and request.pipeline_run_id != session.pipeline_run_id
        ):
            assessment = _get_assessment(
                db,
                request.pipeline_run_id,
                user.id,
            )

            try:
                rag.set_assessment(session_id, assessment)
            except Exception:
                logger.exception("Could not update assistant assessment context.")
                raise HTTPException(
                    status_code=503,
                    detail="Could not update the assistant assessment context.",
                )

            session.pipeline_run_id = request.pipeline_run_id

        # Count valid requests, including ones whose generation later fails,
        # while invalid assessment selections leave activity unchanged.
        session.last_active = time.monotonic()

        try:
            with _generation_semaphore:
                response = rag.ask(
                    request.message,
                    session_id=session_id,
                )
        except Exception:
            logger.exception("RAG assistant generation failed.")
            raise HTTPException(
                status_code=503,
                detail="The career assistant could not generate a response.",
            )

        if not isinstance(response, dict):
            logger.error("RAG returned an invalid response type.")
            raise HTTPException(
                status_code=502,
                detail="The career assistant returned an invalid response.",
            )

        errors = validate_rag_response(response)

        if errors:
            logger.error(
                "RAG response validation failed. Error count: %s",
                len(errors),
            )
            raise HTTPException(
                status_code=502,
                detail="The career assistant returned an invalid response.",
            )

        session.last_active = time.monotonic()

        return response
