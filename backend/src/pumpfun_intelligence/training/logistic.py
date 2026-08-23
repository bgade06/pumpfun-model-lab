"""Deterministic full-batch logistic regression and exact model encoding."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pumpfun_intelligence.training.contracts import (
    FeatureInput,
    LogisticTrainingConfig,
    NumericalTrainingError,
    TrainingContractError,
)

MODEL_PAYLOAD_VERSION = "logistic_model_v1"
ALGORITHM_VERSION = "logistic_full_batch_gd_v1"
PREPROCESSING_VERSION = "zero_impute_standardize_v1"
SCORE_SEMANTICS = "uncalibrated_logistic_score"


def _finite(value: float, *, field: str) -> float:
    if not math.isfinite(value):
        raise NumericalTrainingError(f"{field} must remain finite")
    return value


def _from_hex(value: Any, *, field: str) -> float:
    if not isinstance(value, str):
        raise TrainingContractError(f"{field} must use hexadecimal float encoding")
    try:
        decoded = float.fromhex(value)
    except (OverflowError, ValueError) as exc:
        raise TrainingContractError(f"invalid hexadecimal float for {field}") from exc
    return _finite(decoded, field=field)


def _sigmoid(logit: float) -> float:
    if logit >= 0:
        tail = math.exp(-logit)
        return 1.0 / (1.0 + tail)
    head = math.exp(logit)
    return head / (1.0 + head)


def _logistic_loss(logit: float, label: int) -> float:
    return max(logit, 0.0) - (logit * label) + math.log1p(math.exp(-abs(logit)))


def vectorize_features(
    feature_values: Mapping[str, Any],
    feature_schema: Sequence[FeatureInput],
) -> tuple[float, ...]:
    """Read values only in the artifact-owned order and zero-impute nulls."""

    expected = {feature.key for feature in feature_schema}
    if set(feature_values) != expected:
        raise TrainingContractError("feature values do not match the selected feature set")

    vector = []
    for feature in feature_schema:
        value = feature_values[feature.key]
        if value is None:
            vector.append(0.0)
            continue
        if feature.value_type == "boolean":
            if type(value) is not bool:
                raise TrainingContractError(f"{feature.key} must be a boolean or null")
            vector.append(1.0 if value else 0.0)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise TrainingContractError(f"{feature.key} must be numeric or null")
        try:
            numeric = float(value)
        except (OverflowError, ValueError) as exc:
            raise TrainingContractError(f"{feature.key} cannot be represented as float") from exc
        vector.append(_finite(numeric, field=feature.key))
    return tuple(vector)


def _mean_and_scale(
    columns: Sequence[Sequence[float]],
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    means = []
    scales = []
    for column in columns:
        try:
            mean = math.fsum(column) / len(column)
        except OverflowError as exc:
            raise NumericalTrainingError("feature mean overflowed") from exc
        mean = _finite(mean, field="feature mean")
        deviations = [value - mean for value in column]
        maximum = max(abs(value) for value in deviations)
        if maximum == 0:
            scale = 1.0
        else:
            normalized = [(value / maximum) ** 2 for value in deviations]
            scale = maximum * math.sqrt(math.fsum(normalized) / len(column))
        means.append(mean)
        scales.append(_finite(scale, field="feature scale") or 1.0)
    return tuple(means), tuple(scales)


def _standardize(
    vector: Sequence[float],
    means: Sequence[float],
    scales: Sequence[float],
) -> tuple[float, ...]:
    if not len(vector) == len(means) == len(scales):
        raise TrainingContractError("feature and preprocessing dimensions differ")
    return tuple(
        _finite((value - mean) / scale, field="standardized feature")
        for value, mean, scale in zip(vector, means, scales)
    )


@dataclass(frozen=True)
class LogisticModel:
    feature_schema: tuple[FeatureInput, ...]
    means: tuple[float, ...]
    scales: tuple[float, ...]
    coefficients: tuple[float, ...]
    intercept: float
    config: LogisticTrainingConfig
    negative_class_weight: float
    positive_class_weight: float
    training_rows: int
    training_positives: int
    final_objective: float

    def predict_logit(self, feature_values: Mapping[str, Any]) -> float:
        vector = vectorize_features(feature_values, self.feature_schema)
        standardized = _standardize(vector, self.means, self.scales)
        if len(standardized) != len(self.coefficients):
            raise TrainingContractError("model coefficient dimension differs from input")
        try:
            logit = self.intercept + math.fsum(
                coefficient * value for coefficient, value in zip(self.coefficients, standardized)
            )
        except OverflowError as exc:
            raise NumericalTrainingError("prediction logit overflowed") from exc
        return _finite(logit, field="prediction logit")

    def predict_score(self, feature_values: Mapping[str, Any]) -> float:
        return _sigmoid(self.predict_logit(feature_values))

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_version": MODEL_PAYLOAD_VERSION,
            "family": "logistic_regression",
            "algorithm_version": ALGORITHM_VERSION,
            "preprocessing_version": PREPROCESSING_VERSION,
            "score_semantics": SCORE_SEMANTICS,
            "feature_schema": [feature.as_payload() for feature in self.feature_schema],
            "hyperparameters": {
                "epochs": self.config.epochs,
                "learning_rate_hex": self.config.learning_rate.hex(),
                "l2_hex": self.config.l2.hex(),
                "class_weighting": self.config.class_weighting,
                "decision_threshold_hex": self.config.decision_threshold.hex(),
                "random_seed": self.config.random_seed,
                "missing_value_strategy": self.config.missing_value_strategy,
                "calibration": self.config.calibration,
                "uses_randomness": False,
            },
            "resolved_class_weights": {
                "negative_hex": self.negative_class_weight.hex(),
                "positive_hex": self.positive_class_weight.hex(),
            },
            "preprocessing": {
                "means_hex": [value.hex() for value in self.means],
                "scales_hex": [value.hex() for value in self.scales],
                "standard_deviation": "population",
            },
            "parameters": {
                "coefficients_hex": [value.hex() for value in self.coefficients],
                "intercept_hex": self.intercept.hex(),
            },
            "training_summary": {
                "rows": self.training_rows,
                "positives": self.training_positives,
                "negatives": self.training_rows - self.training_positives,
                "final_objective_hex": self.final_objective.hex(),
            },
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "LogisticModel":
        if payload.get("schema_version") != MODEL_PAYLOAD_VERSION:
            raise TrainingContractError("unsupported logistic model payload")
        if (
            payload.get("family") != "logistic_regression"
            or payload.get("algorithm_version") != ALGORITHM_VERSION
            or payload.get("preprocessing_version") != PREPROCESSING_VERSION
            or payload.get("score_semantics") != SCORE_SEMANTICS
        ):
            raise TrainingContractError("unsupported logistic implementation identity")

        try:
            feature_schema = tuple(
                FeatureInput(
                    key=item["key"],
                    value_type=item["value_type"],
                    nullable=item["nullable"],
                )
                for item in payload["feature_schema"]
            )
            hyperparameters = payload["hyperparameters"]
            if hyperparameters["uses_randomness"] is not False:
                raise TrainingContractError("the v1 solver must remain deterministic")
            config = LogisticTrainingConfig(
                epochs=hyperparameters["epochs"],
                learning_rate=_from_hex(
                    hyperparameters["learning_rate_hex"], field="learning_rate"
                ),
                l2=_from_hex(hyperparameters["l2_hex"], field="l2"),
                class_weighting=hyperparameters["class_weighting"],
                decision_threshold=_from_hex(
                    hyperparameters["decision_threshold_hex"],
                    field="decision_threshold",
                ),
                random_seed=hyperparameters["random_seed"],
                missing_value_strategy=hyperparameters["missing_value_strategy"],
                calibration=hyperparameters["calibration"],
            )
            preprocessing = payload["preprocessing"]
            if preprocessing["standard_deviation"] != "population":
                raise TrainingContractError("unsupported standardization contract")
            parameters = payload["parameters"]
            weights = payload["resolved_class_weights"]
            summary = payload["training_summary"]
            means = tuple(
                _from_hex(value, field="feature mean") for value in preprocessing["means_hex"]
            )
            scales = tuple(
                _from_hex(value, field="feature scale") for value in preprocessing["scales_hex"]
            )
            coefficients = tuple(
                _from_hex(value, field="coefficient") for value in parameters["coefficients_hex"]
            )
        except (KeyError, TypeError) as exc:
            raise TrainingContractError("malformed logistic model payload") from exc

        dimensions = {len(feature_schema), len(means), len(scales), len(coefficients)}
        if len(dimensions) != 1 or not feature_schema:
            raise TrainingContractError("logistic model dimensions differ")
        if any(scale <= 0 for scale in scales):
            raise TrainingContractError("feature scales must be positive")
        training_rows = int(summary["rows"])
        training_positives = int(summary["positives"])
        training_negatives = int(summary["negatives"])
        if (
            training_rows <= 0
            or training_positives <= 0
            or training_negatives <= 0
            or training_positives + training_negatives != training_rows
        ):
            raise TrainingContractError("invalid training label summary")
        negative_weight = _from_hex(weights["negative_hex"], field="negative class weight")
        positive_weight = _from_hex(weights["positive_hex"], field="positive class weight")
        if negative_weight <= 0 or positive_weight <= 0:
            raise TrainingContractError("class weights must be positive")
        final_objective = _from_hex(summary["final_objective_hex"], field="final objective")
        if final_objective < 0:
            raise TrainingContractError("the training objective cannot be negative")
        return cls(
            feature_schema=feature_schema,
            means=means,
            scales=scales,
            coefficients=coefficients,
            intercept=_from_hex(parameters["intercept_hex"], field="intercept"),
            config=config,
            negative_class_weight=negative_weight,
            positive_class_weight=positive_weight,
            training_rows=training_rows,
            training_positives=training_positives,
            final_objective=final_objective,
        )


def fit_logistic(
    vectors: Sequence[Sequence[float]],
    labels: Sequence[bool],
    feature_schema: Sequence[FeatureInput],
    config: LogisticTrainingConfig,
) -> LogisticModel:
    """Fit exactly one model from the chronological training partition."""

    if not vectors or len(vectors) != len(labels):
        raise TrainingContractError("training vectors and labels must be non-empty and aligned")
    feature_count = len(feature_schema)
    if feature_count == 0 or any(len(vector) != feature_count for vector in vectors):
        raise TrainingContractError("training vectors do not match the feature schema")
    if any(type(label) is not bool for label in labels):
        raise TrainingContractError("training labels must be booleans")

    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        raise TrainingContractError("the training partition requires both label classes")

    columns = tuple(tuple(vector[index] for vector in vectors) for index in range(feature_count))
    means, scales = _mean_and_scale(columns)
    standardized = tuple(_standardize(vector, means, scales) for vector in vectors)
    if config.class_weighting == "balanced":
        positive_weight = len(labels) / (2.0 * positives)
        negative_weight = len(labels) / (2.0 * negatives)
    else:
        positive_weight = negative_weight = 1.0
    sample_weights = tuple(positive_weight if label else negative_weight for label in labels)
    total_weight = math.fsum(sample_weights)

    coefficients = [0.0] * feature_count
    intercept = 0.0
    for _ in range(config.epochs):
        errors = []
        for vector, label, sample_weight in zip(standardized, labels, sample_weights):
            logit = intercept + math.fsum(
                coefficient * value for coefficient, value in zip(coefficients, vector)
            )
            error = _sigmoid(_finite(logit, field="training logit")) - int(label)
            errors.append(error * sample_weight)

        gradients = []
        for index, coefficient in enumerate(coefficients):
            data_gradient = (
                math.fsum(error * vector[index] for error, vector in zip(errors, standardized))
                / total_weight
            )
            gradients.append(data_gradient + (config.l2 * coefficient))
        intercept_gradient = math.fsum(errors) / total_weight
        coefficients = [
            _finite(
                coefficient - (config.learning_rate * gradient),
                field="coefficient",
            )
            for coefficient, gradient in zip(coefficients, gradients)
        ]
        intercept = _finite(
            intercept - (config.learning_rate * intercept_gradient),
            field="intercept",
        )

    losses = []
    for vector, label, sample_weight in zip(standardized, labels, sample_weights):
        logit = intercept + math.fsum(
            coefficient * value for coefficient, value in zip(coefficients, vector)
        )
        losses.append(sample_weight * _logistic_loss(logit, int(label)))
    objective = (math.fsum(losses) / total_weight) + (
        0.5 * config.l2 * math.fsum(value * value for value in coefficients)
    )

    return LogisticModel(
        feature_schema=tuple(feature_schema),
        means=means,
        scales=scales,
        coefficients=tuple(coefficients),
        intercept=intercept,
        config=config,
        negative_class_weight=negative_weight,
        positive_class_weight=positive_weight,
        training_rows=len(labels),
        training_positives=positives,
        final_objective=_finite(objective, field="final objective"),
    )
