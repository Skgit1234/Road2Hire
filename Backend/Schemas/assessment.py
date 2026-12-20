from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssessmentCreate(BaseModel):
    resume_id: int = Field(gt=0)
    job_description: str = Field(min_length=1, max_length=20000)

    @field_validator("job_description")
    @classmethod
    def validate_job_description(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Job description cannot be empty.")

        return value


class AssessmentResponse(BaseModel):
    id: int
    user_id: int
    resume_id: int

    status: Literal["pending", "running", "completed", "failed"]

    analysis_mode: str = "job_description"

    pipeline_version: str | None = None
    schema_version: str | None = None

    canonical_output: dict = Field(default_factory=dict)

    error_code: str | None = None
    error_stage: str | None = None
    error_message: str | None = None

    created_at: datetime
    completed_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class AssessmentHistoryResponse(BaseModel):
    total: int
    assessments: list[AssessmentResponse]