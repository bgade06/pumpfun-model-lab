"""Closed MVP registry for supported model-family trainers."""

from types import MappingProxyType
from typing import Protocol

from pumpfun_intelligence.training.contracts import (
    FinalizedTrainingDataset,
    LogisticTrainingConfig,
    TrainingContractError,
    TrainingOutput,
)
from pumpfun_intelligence.training.pipeline import train_finalized_dataset


class ModelTrainer(Protocol):
    family: str

    def train(
        self,
        dataset: FinalizedTrainingDataset,
        config: LogisticTrainingConfig,
    ) -> TrainingOutput: ...


class LogisticRegressionTrainer:
    family = "logistic_regression"

    def train(
        self,
        dataset: FinalizedTrainingDataset,
        config: LogisticTrainingConfig,
    ) -> TrainingOutput:
        return train_finalized_dataset(dataset, config)


_TRAINERS = MappingProxyType({LogisticRegressionTrainer.family: LogisticRegressionTrainer()})


def trainer_for(family: str) -> ModelTrainer:
    """Resolve only code-owned trainers; user-provided imports are not executable."""

    try:
        return _TRAINERS[family]
    except KeyError as exc:
        raise TrainingContractError(f"unsupported model family: {family}") from exc


def supported_model_families() -> tuple[str, ...]:
    return tuple(_TRAINERS)
