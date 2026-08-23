"""Pure contracts shared by fitting, persistence, and artifact scoring."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Literal

Partition = Literal["train", "validation", "test"]
FeatureValueType = Literal["number", "boolean"]
ClassWeighting = Literal["balanced", "none"]


class TrainingContractError(ValueError):
    """An immutable dataset or model contract cannot be executed safely."""


class NumericalTrainingError(TrainingContractError, ArithmeticError):
    """Fitting or scoring produced a non-finite numeric result."""


@dataclass(frozen=True)
class FeatureInput:
    key: str
    value_type: FeatureValueType
    nullable: bool = False

    def __post_init__(self) -> None:
        if not self.key:
            raise TrainingContractError("feature keys cannot be empty")
        if self.value_type not in {"number", "boolean"}:
            raise TrainingContractError(f"unsupported feature type: {self.value_type}")

    def as_payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value_type": self.value_type,
            "nullable": self.nullable,
        }


@dataclass(frozen=True)
class TrainingInputRow:
    dataset_row_id: int
    row_hash: str
    mint: str
    launch_observed_at: datetime
    partition: Partition
    fixed_label: bool
    feature_values: Mapping[str, Any]
    disposition: Literal["included"] = "included"

    def __post_init__(self) -> None:
        if self.dataset_row_id <= 0:
            raise TrainingContractError("dataset row IDs must be positive")
        if not self.row_hash or not self.mint:
            raise TrainingContractError("dataset rows require identity fields")
        if self.partition not in {"train", "validation", "test"}:
            raise TrainingContractError(f"unsupported partition: {self.partition}")
        if type(self.fixed_label) is not bool:
            raise TrainingContractError("fixed labels must be booleans")
        if self.disposition != "included":
            raise TrainingContractError("model fitting accepts included rows only")
        object.__setattr__(self, "feature_values", MappingProxyType(dict(self.feature_values)))


@dataclass(frozen=True)
class FinalizedTrainingDataset:
    dataset_id: str
    fingerprint: str
    dataset_schema_version: str
    feature_catalog_version: str
    feature_schema_version: str
    selected_feature_keys: tuple[str, ...]
    feature_schema: tuple[FeatureInput, ...]
    finalized_at: datetime | None
    rows: tuple[TrainingInputRow, ...]

    def __post_init__(self) -> None:
        if self.finalized_at is None:
            raise TrainingContractError("training datasets must be finalized")
        if not self.dataset_id or not self.fingerprint:
            raise TrainingContractError("training datasets require immutable identity")
        if not self.selected_feature_keys:
            raise TrainingContractError("at least one feature is required")
        if len(set(self.selected_feature_keys)) != len(self.selected_feature_keys):
            raise TrainingContractError("selected feature keys must be unique")
        schema_keys = tuple(feature.key for feature in self.feature_schema)
        if schema_keys != self.selected_feature_keys:
            raise TrainingContractError("feature schema order must match the dataset feature order")
        row_ids = [row.dataset_row_id for row in self.rows]
        if len(set(row_ids)) != len(row_ids):
            raise TrainingContractError("dataset row IDs must be unique")

    def ordered_rows(self) -> tuple[TrainingInputRow, ...]:
        return tuple(
            sorted(
                self.rows,
                key=lambda row: (
                    row.launch_observed_at,
                    row.mint,
                    row.dataset_row_id,
                ),
            )
        )


@dataclass(frozen=True)
class LogisticTrainingConfig:
    epochs: int = 400
    learning_rate: float = 0.3
    l2: float = 0.001
    class_weighting: ClassWeighting = "balanced"
    decision_threshold: float = 0.5
    random_seed: int = 42
    missing_value_strategy: Literal["zero"] = "zero"
    calibration: Literal["none"] = "none"

    def __post_init__(self) -> None:
        numeric_fields = (self.learning_rate, self.l2, self.decision_threshold)
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in numeric_fields
        ):
            raise TrainingContractError("numeric hyperparameters must be numbers")
        object.__setattr__(self, "learning_rate", float(self.learning_rate))
        object.__setattr__(self, "l2", float(self.l2))
        object.__setattr__(self, "decision_threshold", float(self.decision_threshold))
        if type(self.epochs) is not int or type(self.random_seed) is not int:
            raise TrainingContractError("epochs and random_seed must be integers")
        if not 50 <= self.epochs <= 5000:
            raise TrainingContractError("epochs must be between 50 and 5000")
        if not 0 < self.learning_rate <= 1:
            raise TrainingContractError("learning_rate must be in (0, 1]")
        if not 0 <= self.l2 <= 1:
            raise TrainingContractError("l2 must be in [0, 1]")
        if self.class_weighting not in {"balanced", "none"}:
            raise TrainingContractError("unsupported class weighting")
        if not 0 < self.decision_threshold < 1:
            raise TrainingContractError("decision_threshold must be in (0, 1)")
        if not 0 <= self.random_seed <= 2_147_483_647:
            raise TrainingContractError("random_seed is outside the supported range")
        if self.missing_value_strategy != "zero" or self.calibration != "none":
            raise TrainingContractError("unsupported preprocessing or calibration")


@dataclass(frozen=True)
class PredictionRecord:
    dataset_row_id: int
    dataset_row_hash: str
    mint: str
    partition: Partition
    fixed_label: bool
    input_hash: str
    logit_hex: str
    score_hex: str
    predicted_label: bool
    prediction_hash: str

    def __post_init__(self) -> None:
        try:
            logit = float.fromhex(self.logit_hex)
            score = float.fromhex(self.score_hex)
        except (TypeError, ValueError) as exc:
            raise TrainingContractError("predictions require hexadecimal floats") from exc
        if not math.isfinite(logit) or not math.isfinite(score) or not 0 <= score <= 1:
            raise NumericalTrainingError("prediction values must be finite and bounded")
        if type(self.fixed_label) is not bool or type(self.predicted_label) is not bool:
            raise TrainingContractError("prediction labels must be booleans")
        if self.partition not in {"train", "validation", "test"}:
            raise TrainingContractError("prediction partition is unsupported")
        if not self.dataset_row_hash or not self.input_hash or not self.prediction_hash:
            raise TrainingContractError("predictions require content identities")

    @property
    def logit(self) -> float:
        return float.fromhex(self.logit_hex)

    @property
    def score(self) -> float:
        return float.fromhex(self.score_hex)

    def identity_payload(self) -> dict[str, Any]:
        return {
            "dataset_row_id": self.dataset_row_id,
            "dataset_row_hash": self.dataset_row_hash,
            "mint": self.mint,
            "partition": self.partition,
            "fixed_label": self.fixed_label,
            "input_hash": self.input_hash,
            "logit_hex": self.logit_hex,
            "score_hex": self.score_hex,
            "predicted_label": self.predicted_label,
        }

    def as_payload(self) -> dict[str, Any]:
        return {**self.identity_payload(), "prediction_hash": self.prediction_hash}


@dataclass(frozen=True)
class MetricValue:
    value: float | None
    undefined_reason: str | None = None

    def __post_init__(self) -> None:
        if (self.value is None) == (self.undefined_reason is None):
            raise TrainingContractError("metrics require either a value or an undefined reason")
        if self.value is not None and not math.isfinite(self.value):
            raise NumericalTrainingError("metric values must be finite")

    def as_payload(self) -> dict[str, str | None]:
        return {
            "value_hex": self.value.hex() if self.value is not None else None,
            "undefined_reason": self.undefined_reason,
        }


@dataclass(frozen=True)
class TrainingOutput:
    model_payload: dict[str, Any]
    model_fingerprint: str
    predictions: tuple[PredictionRecord, ...]
    prediction_fingerprint: str
    evaluation: dict[str, Any]
    artifact_payload: dict[str, Any]
