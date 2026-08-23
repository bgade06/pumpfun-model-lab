"""Strict version-one experiment submission and capability contracts."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pumpfun_intelligence.feature_catalog import FEATURE_NAMES, FEATURE_WINDOWS


class ContractModel(BaseModel):
    """Strict base for persisted/versioned API contracts."""

    model_config = ConfigDict(extra="forbid")


class NumericParameterCapability(ContractModel):
    """Validation bounds plus the UI's recommended input increment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    default: int | float
    minimum: int | float
    maximum: int | float
    minimum_exclusive: bool
    maximum_exclusive: bool
    step: int | float


class DatasetNumericParameters(ContractModel):
    minimum_completeness: NumericParameterCapability


class LogisticNumericParameters(ContractModel):
    epochs: NumericParameterCapability
    learning_rate: NumericParameterCapability
    l2: NumericParameterCapability
    random_seed: NumericParameterCapability


class EvaluationNumericParameters(ContractModel):
    validation_fraction: NumericParameterCapability
    test_fraction: NumericParameterCapability
    decision_threshold: NumericParameterCapability
    split_fraction_sum_maximum: float


class ExperimentNumericParameters(ContractModel):
    dataset: DatasetNumericParameters
    logistic_regression: LogisticNumericParameters
    evaluation: EvaluationNumericParameters


DATASET_MINIMUM_COMPLETENESS = NumericParameterCapability(
    default=0.8,
    minimum=0.0,
    maximum=1.0,
    minimum_exclusive=False,
    maximum_exclusive=False,
    step=0.01,
)
LOGISTIC_EPOCHS = NumericParameterCapability(
    default=400,
    minimum=50,
    maximum=5000,
    minimum_exclusive=False,
    maximum_exclusive=False,
    step=50,
)
LOGISTIC_LEARNING_RATE = NumericParameterCapability(
    default=0.3,
    minimum=0.0,
    maximum=1.0,
    minimum_exclusive=True,
    maximum_exclusive=False,
    step=0.01,
)
LOGISTIC_L2 = NumericParameterCapability(
    default=0.001,
    minimum=0.0,
    maximum=1.0,
    minimum_exclusive=False,
    maximum_exclusive=False,
    step=0.001,
)
LOGISTIC_RANDOM_SEED = NumericParameterCapability(
    default=42,
    minimum=0,
    maximum=2147483647,
    minimum_exclusive=False,
    maximum_exclusive=False,
    step=1,
)
EVALUATION_VALIDATION_FRACTION = NumericParameterCapability(
    default=0.2,
    minimum=0.0,
    maximum=0.5,
    minimum_exclusive=False,
    maximum_exclusive=True,
    step=0.01,
)
EVALUATION_TEST_FRACTION = NumericParameterCapability(
    default=0.2,
    minimum=0.0,
    maximum=0.5,
    minimum_exclusive=True,
    maximum_exclusive=True,
    step=0.01,
)
EVALUATION_DECISION_THRESHOLD = NumericParameterCapability(
    default=0.5,
    minimum=0.0,
    maximum=1.0,
    minimum_exclusive=True,
    maximum_exclusive=True,
    step=0.01,
)
EVALUATION_SPLIT_FRACTION_SUM_MAXIMUM = 0.5

EXPERIMENT_NUMERIC_PARAMETERS = ExperimentNumericParameters(
    dataset=DatasetNumericParameters(
        minimum_completeness=DATASET_MINIMUM_COMPLETENESS,
    ),
    logistic_regression=LogisticNumericParameters(
        epochs=LOGISTIC_EPOCHS,
        learning_rate=LOGISTIC_LEARNING_RATE,
        l2=LOGISTIC_L2,
        random_seed=LOGISTIC_RANDOM_SEED,
    ),
    evaluation=EvaluationNumericParameters(
        validation_fraction=EVALUATION_VALIDATION_FRACTION,
        test_fraction=EVALUATION_TEST_FRACTION,
        decision_threshold=EVALUATION_DECISION_THRESHOLD,
        split_fraction_sum_maximum=EVALUATION_SPLIT_FRACTION_SUM_MAXIMUM,
    ),
)


def _numeric_field(parameter: NumericParameterCapability):
    """Build validation from the same bounds published to API clients."""
    return Field(
        default=parameter.default,
        ge=None if parameter.minimum_exclusive else parameter.minimum,
        gt=parameter.minimum if parameter.minimum_exclusive else None,
        le=None if parameter.maximum_exclusive else parameter.maximum,
        lt=parameter.maximum if parameter.maximum_exclusive else None,
    )


class GraduationTargetSpec(ContractModel):
    type: Literal["graduated_within"] = "graduated_within"
    horizon_seconds: int = Field(default=21600, ge=300, le=604800)


class DatasetSpec(ContractModel):
    training_start: datetime
    training_end: datetime
    observation_horizon_seconds: int = 60
    target: GraduationTargetSpec = Field(default_factory=GraduationTargetSpec)
    minimum_completeness: float = _numeric_field(DATASET_MINIMUM_COMPLETENESS)

    @field_validator("observation_horizon_seconds")
    @classmethod
    def validate_observation_horizon(cls, value: int) -> int:
        if value not in FEATURE_WINDOWS:
            raise ValueError(f"observation horizon must be one of {FEATURE_WINDOWS}")
        return value

    @model_validator(mode="after")
    def validate_interval(self) -> "DatasetSpec":
        if self.training_start.tzinfo is None or self.training_end.tzinfo is None:
            raise ValueError("training_start and training_end must include a timezone")
        if self.training_end <= self.training_start:
            raise ValueError("training_end must be after training_start")
        # Equivalent offsets must normalize to the same persisted specification.
        self.training_start = self.training_start.astimezone(timezone.utc)
        self.training_end = self.training_end.astimezone(timezone.utc)
        return self


class LogisticHyperparameters(ContractModel):
    epochs: int = _numeric_field(LOGISTIC_EPOCHS)
    learning_rate: float = _numeric_field(LOGISTIC_LEARNING_RATE)
    l2: float = _numeric_field(LOGISTIC_L2)


class ModelSpec(ContractModel):
    family: Literal["logistic_regression"] = "logistic_regression"
    class_weighting: Literal["balanced", "none"] = "balanced"
    calibration: Literal["none", "platt", "isotonic"] = "none"
    missing_value_strategy: Literal["zero"] = "zero"
    random_seed: int = _numeric_field(LOGISTIC_RANDOM_SEED)
    hyperparameters: LogisticHyperparameters = Field(default_factory=LogisticHyperparameters)


class EvaluationSpec(ContractModel):
    split: Literal["chronological"] = "chronological"
    validation_fraction: float = _numeric_field(EVALUATION_VALIDATION_FRACTION)
    test_fraction: float = _numeric_field(EVALUATION_TEST_FRACTION)
    decision_threshold: float = _numeric_field(EVALUATION_DECISION_THRESHOLD)

    @model_validator(mode="after")
    def preserve_training_partition(self) -> "EvaluationSpec":
        if self.validation_fraction + self.test_fraction > EVALUATION_SPLIT_FRACTION_SUM_MAXIMUM:
            raise ValueError(
                "validation_fraction + test_fraction cannot exceed "
                f"{EVALUATION_SPLIT_FRACTION_SUM_MAXIMUM}"
            )
        return self


class ExperimentSpec(ContractModel):
    schema_version: Literal["experiment_spec_v1"] = "experiment_spec_v1"
    feature_catalog_version: Literal["feature_catalog_v2"] = "feature_catalog_v2"
    feature_schema_version: Literal["causal_features_v1"] = "causal_features_v1"
    name: str = Field(min_length=1, max_length=120)
    dataset: DatasetSpec
    features: list[str] = Field(default_factory=lambda: list(FEATURE_NAMES), min_length=1)
    model: ModelSpec = Field(default_factory=ModelSpec)
    evaluation: EvaluationSpec = Field(default_factory=EvaluationSpec)


class ValidationIssue(ContractModel):
    code: str
    field: str
    message: str


class ExperimentValidationResponse(ContractModel):
    valid: bool
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]
    normalized_spec: ExperimentSpec


class FeatureDefinitionResponse(ContractModel):
    key: str
    label: str
    description: str
    value_type: Literal["number", "boolean"]
    source: str
    minimum_observation_seconds: int
    nullable: bool
    unit: str | None
    caveat: str | None


class ExperimentCapabilitiesResponse(ContractModel):
    feature_catalog_version: str
    feature_schema_version: str
    feature_row_versions: list[str]
    experiment_schema_version: str
    observation_horizons_seconds: list[int]
    supported_target: GraduationTargetSpec
    model_families: list[str]
    class_weightings: list[str]
    calibrations: list[str]
    missing_value_strategies: list[str]
    evaluation_splits: list[str]
    numeric_parameters: ExperimentNumericParameters
    features: list[FeatureDefinitionResponse]
