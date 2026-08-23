"""Versioned feature-capability and experiment-validation HTTP endpoints."""

from fastapi import APIRouter

from pumpfun_intelligence.experiments.schemas import (
    EXPERIMENT_NUMERIC_PARAMETERS,
    ExperimentCapabilitiesResponse,
    ExperimentSpec,
    ExperimentValidationResponse,
    GraduationTargetSpec,
)
from pumpfun_intelligence.experiments.validation import (
    SUPPORTED_CALIBRATIONS,
    SUPPORTED_LABEL_HORIZON_SECONDS,
    validate_experiment_spec,
)
from pumpfun_intelligence.feature_catalog import (
    FEATURE_CATALOG_VERSION,
    FEATURE_DEFINITIONS,
    FEATURE_ROW_VERSIONS,
    FEATURE_SCHEMA_VERSION,
    FEATURE_WINDOWS,
)

router = APIRouter(prefix="/api/v1", tags=["experiments"])


@router.get("/experiment-capabilities", response_model=ExperimentCapabilitiesResponse)
async def experiment_capabilities() -> ExperimentCapabilitiesResponse:
    """Return the versioned feature/model choices the experiment UI may expose."""
    return ExperimentCapabilitiesResponse(
        feature_catalog_version=FEATURE_CATALOG_VERSION,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        feature_row_versions=list(FEATURE_ROW_VERSIONS),
        experiment_schema_version="experiment_spec_v1",
        observation_horizons_seconds=list(FEATURE_WINDOWS),
        supported_target=GraduationTargetSpec(horizon_seconds=SUPPORTED_LABEL_HORIZON_SECONDS),
        model_families=["logistic_regression"],
        class_weightings=["balanced", "none"],
        calibrations=list(SUPPORTED_CALIBRATIONS),
        missing_value_strategies=["zero"],
        evaluation_splits=["chronological"],
        numeric_parameters=EXPERIMENT_NUMERIC_PARAMETERS,
        features=[definition.as_dict() for definition in FEATURE_DEFINITIONS],
    )


@router.post(
    "/experiment-specs/validate",
    response_model=ExperimentValidationResponse,
)
async def validate_specification(spec: ExperimentSpec) -> ExperimentValidationResponse:
    """Normalize and validate a draft without persisting or executing it."""
    return validate_experiment_spec(spec)
