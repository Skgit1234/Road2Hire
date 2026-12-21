import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from AI.Pipeline import analyze_resume_for_job
from Models.pipeline_run import PipelineRun
from Models.resume import Resume
from Models.user import User
from Services.file_service import get_resume_file_path
from Services.assessment_validation import (
    SUCCESSFUL_ASSESSMENT_STATUSES,
    validate_job_assessment_output,
)

logger = logging.getLogger(__name__)


class AssessmentResumeNotFound(Exception):
    pass


class AssessmentResumeFileError(Exception):
    pass


class AssessmentProcessingError(Exception):
    pass


def _make_json_safe(data: dict[str, Any]) -> dict[str, Any]:
    """Ensure the AI result can be stored in PostgreSQL JSONB."""

    try:
        return json.loads(
            json.dumps(
                data,
                ensure_ascii=False,
                allow_nan=False,
            )
        )
    except (TypeError, ValueError) as exc:
        raise AssessmentProcessingError(
            "AI pipeline returned an invalid result format."
        ) from exc


def _handle_assessment_failure(
    db: Session,
    run: PipelineRun,
    exc: Exception,
) -> None:
    db.rollback()

    logger.error(
        "Assessment processing failed for run %s",
        run.id,
        exc_info=(type(exc), exc, exc.__traceback__),
    )

    try:
        failed_run = (
            db.query(PipelineRun)
            .filter(PipelineRun.id == run.id)
            .first()
        )

        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.error_code = "ASSESSMENT_PROCESSING_ERROR"
            failed_run.error_stage = "ai_pipeline"
            failed_run.error_message = (
                "An unexpected error occurred during assessment."
            )
            failed_run.completed_at = datetime.now(timezone.utc)

            db.commit()

    except SQLAlchemyError:
        db.rollback()
        logger.exception(
            "Could not save failed assessment run %s",
            run.id,
        )

    # Keep the public service/API error generic even for a more specific
    # internal AssessmentProcessingError.
    raise AssessmentProcessingError(
        "Assessment processing failed."
    ) from exc


def run_job_assessment(
    db: Session,
    user: User,
    resume_id: int,
    job_description: str,
) -> PipelineRun:
    """
    Run job-specific resume analysis and persist the result.

    Each submission creates a new PipelineRun.
    """

    # 1. Verify resume ownership.
    resume = (
        db.query(Resume)
        .filter(
            Resume.id == resume_id,
            Resume.user_id == user.id,
        )
        .first()
    )

    if resume is None:
        raise AssessmentResumeNotFound(
            "Resume not found."
        )

    # 2. Validate the stored resume file.
    try:
        resume_path = get_resume_file_path(resume.file_path)
    except ValueError as exc:
        raise AssessmentResumeFileError(
            "The selected resume file is invalid."
        ) from exc

    if not resume_path.is_file():
        raise AssessmentResumeFileError(
            "The uploaded resume file could not be found."
        )

    if resume_path.suffix.casefold() != ".pdf":
        raise AssessmentResumeFileError(
            "The selected resume is not a PDF."
        )

    if resume_path.stat().st_size == 0:
        raise AssessmentResumeFileError(
            "The selected resume file is empty."
        )

    # 3. Create a new pipeline run.
    run = PipelineRun(
        user_id=user.id,
        resume_id=resume.id,
        selection_mode="explicit",
        status="pending",
        pipeline_version="2.0.0",
        schema_version="2.0.0",
        canonical_output={
            "analysis_mode": "job_description",
            "job_description": job_description,
        },
    )

    try:
        db.add(run)
        db.commit()
        db.refresh(run)

    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Could not create assessment run for user %s",
            user.id,
        )
        raise AssessmentProcessingError(
            "Could not create assessment."
        ) from exc

    # 4. Mark the run as processing.
    try:
        run.status = "running"
        db.commit()

    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Could not update assessment status for run %s",
            run.id,
        )
        raise AssessmentProcessingError(
            "Could not start assessment."
        ) from exc

    # 5. Execute the existing job-specific AI pipeline.
    try:
        result = analyze_resume_for_job(
            resume_input=resume_path,
            job_description=job_description,
            enable_experimental_readiness=False,
        )

        if not isinstance(result, dict):
            raise ValueError("AI pipeline returned an unexpected result.")

        if result.get("analysis_mode") != "job_description":
            raise ValueError("AI pipeline returned an invalid assessment mode.")
        result["job_description"] = job_description

        safe_result = _make_json_safe(result)
        validation_errors = validate_job_assessment_output(safe_result)

        if safe_result.get("status") == "error":
            error = safe_result.get("error")
            error = error if isinstance(error, dict) else {}

            run.status = "failed"
            run.error_code = error.get(
                "error_code", "ASSESSMENT_FAILED"
            )
            run.error_stage = "ai_pipeline"
            run.error_message = error.get(
                "message",
                "The AI pipeline could not process this assessment.",
            )
        else:
            if (
                safe_result.get("status") not in SUCCESSFUL_ASSESSMENT_STATUSES
                or validation_errors
            ):
                raise ValueError("AI pipeline returned an invalid assessment output.")

            run.status = "completed"
            run.pipeline_version = safe_result.get(
                "pipeline_version", "2.0.0"
            )
            run.schema_version = safe_result.get(
                "schema_version", "2.0.0"
            )
            run.error_code = None
            run.error_stage = None
            run.error_message = None

        run.canonical_output = safe_result
        run.completed_at = datetime.now(timezone.utc)

        db.commit()
        db.refresh(run)

        return run

    except AssessmentProcessingError as exc:
        _handle_assessment_failure(db, run, exc)

    except Exception as exc:
        _handle_assessment_failure(db, run, exc)
