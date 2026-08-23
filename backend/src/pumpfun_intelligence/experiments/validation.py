"""Semantic and point-in-time validation for experiment specifications."""

from datetime import datetime, timedelta, timezone

from pumpfun_intelligence.experiments.schemas import (
    ExperimentSpec,
    ExperimentValidationResponse,
    ValidationIssue,
)
from pumpfun_intelligence.feature_catalog import FEATURES_BY_KEY

SUPPORTED_LABEL_HORIZON_SECONDS = 21600
SUPPORTED_CALIBRATIONS = ("none",)


def validate_experiment_spec(
    spec: ExperimentSpec,
    *,
    as_of: datetime | None = None,
) -> ExperimentValidationResponse:
    """Validate capabilities and point-in-time safety beyond Pydantic's shape checks."""
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    current_time = as_of or datetime.now(timezone.utc)

    if spec.dataset.training_end > current_time:
        errors.append(
            ValidationIssue(
                code="future_training_interval",
                field="dataset.training_end",
                message="Historical training intervals cannot end in the future.",
            )
        )
    elif (
        spec.dataset.training_end + timedelta(seconds=spec.dataset.target.horizon_seconds)
        > current_time
    ):
        errors.append(
            ValidationIssue(
                code="immature_training_interval",
                field="dataset.training_end",
                message="The full target horizon must elapse before this interval is trainable.",
            )
        )

    duplicates = sorted({key for key in spec.features if spec.features.count(key) > 1})
    if duplicates:
        errors.append(
            ValidationIssue(
                code="duplicate_features",
                field="features",
                message=f"Feature selections must be unique: {', '.join(duplicates)}",
            )
        )

    unknown = sorted(set(spec.features) - set(FEATURES_BY_KEY))
    if unknown:
        errors.append(
            ValidationIssue(
                code="unknown_features",
                field="features",
                message=f"Unknown feature keys: {', '.join(unknown)}",
            )
        )

    for key in sorted(set(spec.features) & set(FEATURES_BY_KEY)):
        feature = FEATURES_BY_KEY[key]
        if feature.minimum_observation_seconds > spec.dataset.observation_horizon_seconds:
            errors.append(
                ValidationIssue(
                    code="feature_not_available_at_horizon",
                    field="features",
                    message=(
                        f"{key} requires at least {feature.minimum_observation_seconds}s "
                        f"but this experiment observes {spec.dataset.observation_horizon_seconds}s"
                    ),
                )
            )
        if feature.caveat:
            warnings.append(
                ValidationIssue(
                    code="feature_caveat",
                    field=f"features.{key}",
                    message=feature.caveat,
                )
            )

    if spec.dataset.target.horizon_seconds != SUPPORTED_LABEL_HORIZON_SECONDS:
        errors.append(
            ValidationIssue(
                code="unsupported_label_horizon",
                field="dataset.target.horizon_seconds",
                message=(
                    "Experiment v1 fixes the graduation target at 21600 seconds; Step 3 "
                    "materializes that run-specific label from launch and migration timestamps."
                ),
            )
        )

    if spec.dataset.observation_horizon_seconds >= spec.dataset.target.horizon_seconds:
        errors.append(
            ValidationIssue(
                code="observation_not_before_target",
                field="dataset.observation_horizon_seconds",
                message="The observation horizon must be earlier than the target horizon.",
            )
        )

    if spec.model.calibration not in SUPPORTED_CALIBRATIONS:
        errors.append(
            ValidationIssue(
                code="unsupported_calibration",
                field="model.calibration",
                message=(
                    f"Calibration '{spec.model.calibration}' is not implemented yet; "
                    "use 'none' for the Step 1 contract."
                ),
            )
        )

    duration = spec.dataset.training_end - spec.dataset.training_start
    if duration < timedelta(days=7):
        warnings.append(
            ValidationIssue(
                code="short_training_interval",
                field="dataset",
                message=(
                    "Training intervals shorter than seven days may not represent regime changes."
                ),
            )
        )

    if spec.model.class_weighting == "balanced" and spec.model.calibration == "none":
        warnings.append(
            ValidationIssue(
                code="uncalibrated_score",
                field="model",
                message=(
                    "Balanced class weights change the fitted class prior; the output must be "
                    "presented as a ranking score, not a natural graduation probability."
                ),
            )
        )

    return ExperimentValidationResponse(
        valid=not errors,
        errors=errors,
        warnings=warnings,
        normalized_spec=spec,
    )
