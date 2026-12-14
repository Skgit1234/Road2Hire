"""Road2Hire Phase 5: Job-Specific Feature Engineering module."""

from AI.Feature_Engineering.feature_schema import (
    JOB_FEATURE_SCHEMA_VERSION,
    JOB_READINESS_FEATURE_NAMES,
    LEAKAGE_FORBIDDEN_KEYS,
    V2_CORE_FEATURE_NAMES,
    V2_CORE_SCHEMA_VERSION,
    validate_feature_payload,
)
from AI.Feature_Engineering.job_feature_extractor import (
    compute_non_overlapping_experience_years,
    extract_job_readiness_features,
)

__all__ = [
    "JOB_FEATURE_SCHEMA_VERSION",
    "JOB_READINESS_FEATURE_NAMES",
    "LEAKAGE_FORBIDDEN_KEYS",
    "V2_CORE_FEATURE_NAMES",
    "V2_CORE_SCHEMA_VERSION",
    "compute_non_overlapping_experience_years",
    "extract_job_readiness_features",
    "validate_feature_payload",
]
