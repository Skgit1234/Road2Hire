import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from Api.profile import get_current_user
from Core.database import get_db
from Models.pipeline_run import PipelineRun
from Models.user import User
from Schemas.assessment import (
    AssessmentCreate,
    AssessmentHistoryResponse,
    AssessmentResponse,
)
from Services.assessment_service import (
    AssessmentProcessingError,
    AssessmentResumeFileError,
    AssessmentResumeNotFound,
    run_job_assessment,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assessments", tags=["Job Assessments"])


@router.post(
    "",
    response_model=AssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_assessment(
    details: AssessmentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return run_job_assessment(
            db=db,
            user=user,
            resume_id=details.resume_id,
            job_description=details.job_description,
        )

    except AssessmentResumeNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except AssessmentResumeFileError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    except AssessmentProcessingError as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc


@router.get(
    "",
    response_model=AssessmentHistoryResponse,
)
def get_assessment_history(
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        query = db.query(PipelineRun).filter(
            PipelineRun.user_id == user.id,
            PipelineRun.canonical_output["analysis_mode"].astext
            == "job_description",
        )

        total = query.count()

        assessments = (
            query.order_by(
                PipelineRun.created_at.desc(),
                PipelineRun.id.desc(),
            )
            .offset(offset)
            .limit(limit)
            .all()
        )

        return {
            "total": total,
            "assessments": assessments,
        }

    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Could not retrieve assessment history for user %s",
            user.id,
        )
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve assessment history.",
        ) from exc


@router.get(
    "/{run_id}",
    response_model=AssessmentResponse,
)
def get_assessment(
    run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        assessment = (
            db.query(PipelineRun)
            .filter(
                PipelineRun.id == run_id,
                PipelineRun.user_id == user.id,
                PipelineRun.canonical_output["analysis_mode"].astext
                == "job_description",
            )
            .first()
        )

        if assessment is None:
            raise HTTPException(
                status_code=404,
                detail="Assessment not found.",
            )

        return assessment

    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Could not retrieve assessment %s for user %s",
            run_id,
            user.id,
        )
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve assessment.",
        ) from exc