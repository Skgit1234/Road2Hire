"""Road2Hire Central Career Readiness Pipeline Package.

Provides the end-to-end orchestration module for candidate resume intelligence,
skill gap detection, readiness prediction, SHAP explainability, and learning roadmaps.
"""

from __future__ import annotations

from AI.Pipeline.job_pipeline import (
    JOB_PIPELINE_SCHEMA_VERSION,
    JOB_PIPELINE_VERSION,
    analyze_resume_for_job,
)
from AI.Pipeline.pipeline import (
    PipelineError,
    ResumeValidationError,
    Road2HirePipeline,
    get_pipeline,
    process_resume,
)
from AI.Pipeline.pipeline_schema import (
    LearningRoadmap,
    PipelineErrorDetails,
    ReadinessPredictionData,
    RoadmapItem,
    RoadmapPhase,
    SelectedOccupation,
    SHAPExplanationData,
    UnifiedPipelineResult,
    create_error_response,
)
from AI.Pipeline.report_generator import ReportGenerator
from AI.Pipeline.roadmap_generator import RoadmapGenerator
from AI.Pipeline.target_occupation_selector import (
    OccupationSelectionError,
    TargetOccupationSelector,
)

__all__ = [
    "Road2HirePipeline",
    "get_pipeline",
    "process_resume",
    "analyze_resume_for_job",
    "JOB_PIPELINE_SCHEMA_VERSION",
    "JOB_PIPELINE_VERSION",
    "PipelineError",
    "ResumeValidationError",
    "OccupationSelectionError",
    "SelectedOccupation",
    "RoadmapItem",
    "RoadmapPhase",
    "LearningRoadmap",
    "ReadinessPredictionData",
    "SHAPExplanationData",
    "UnifiedPipelineResult",
    "PipelineErrorDetails",
    "create_error_response",
    "TargetOccupationSelector",
    "RoadmapGenerator",
    "ReportGenerator",
]
