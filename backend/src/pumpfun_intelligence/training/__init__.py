"""Versioned deterministic model training and evaluation."""

from pumpfun_intelligence.training.contracts import (
    FeatureInput,
    FinalizedTrainingDataset,
    LogisticTrainingConfig,
    NumericalTrainingError,
    PredictionRecord,
    TrainingContractError,
    TrainingInputRow,
    TrainingOutput,
)
from pumpfun_intelligence.training.pipeline import (
    train_finalized_dataset,
    validate_training_output,
)
from pumpfun_intelligence.training.registry import (
    ModelTrainer,
    supported_model_families,
    trainer_for,
)

__all__ = [
    "FeatureInput",
    "FinalizedTrainingDataset",
    "LogisticTrainingConfig",
    "ModelTrainer",
    "NumericalTrainingError",
    "PredictionRecord",
    "TrainingContractError",
    "TrainingInputRow",
    "TrainingOutput",
    "supported_model_families",
    "train_finalized_dataset",
    "trainer_for",
    "validate_training_output",
]
