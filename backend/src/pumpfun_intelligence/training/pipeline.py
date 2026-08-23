"""Train and evaluate one finalized immutable dataset snapshot."""

from typing import Any

from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.training.contracts import (
    FinalizedTrainingDataset,
    LogisticTrainingConfig,
    PredictionRecord,
    TrainingContractError,
    TrainingOutput,
)
from pumpfun_intelligence.training.evaluation import evaluate_predictions
from pumpfun_intelligence.training.logistic import (
    LogisticModel,
    fit_logistic,
    vectorize_features,
)

TRAINING_OUTPUT_VERSION = "training_output_v1"


def _prediction(
    *,
    row: Any,
    model: LogisticModel,
) -> PredictionRecord:
    raw_vector = vectorize_features(row.feature_values, model.feature_schema)
    input_hash = fingerprint_json(
        {
            "dataset_row_hash": row.row_hash,
            "feature_keys": [feature.key for feature in model.feature_schema],
            "values_hex": [value.hex() for value in raw_vector],
        }
    )
    logit = model.predict_logit(row.feature_values)
    score = model.predict_score(row.feature_values)
    identity = {
        "dataset_row_id": row.dataset_row_id,
        "dataset_row_hash": row.row_hash,
        "mint": row.mint,
        "partition": row.partition,
        "fixed_label": row.fixed_label,
        "input_hash": input_hash,
        "logit_hex": logit.hex(),
        "score_hex": score.hex(),
        "predicted_label": score >= model.config.decision_threshold,
    }
    return PredictionRecord(
        **identity,
        prediction_hash=fingerprint_json(identity),
    )


def train_finalized_dataset(
    dataset: FinalizedTrainingDataset,
    config: LogisticTrainingConfig,
) -> TrainingOutput:
    """Fit on train only, then score every included chronological partition."""

    ordered_rows = dataset.ordered_rows()
    if not ordered_rows:
        raise TrainingContractError("the finalized dataset has no included rows")
    vectors = {
        row.dataset_row_id: vectorize_features(row.feature_values, dataset.feature_schema)
        for row in ordered_rows
    }
    training_rows = [row for row in ordered_rows if row.partition == "train"]
    model = fit_logistic(
        [vectors[row.dataset_row_id] for row in training_rows],
        [row.fixed_label for row in training_rows],
        dataset.feature_schema,
        config,
    )
    model_payload = model.to_payload()

    # Predictions come from the persisted representation, not the fit-time object.
    restored = LogisticModel.from_payload(model_payload)
    predictions = tuple(_prediction(row=row, model=restored) for row in ordered_rows)
    model_fingerprint = fingerprint_json(model_payload)
    prediction_fingerprint = fingerprint_json(
        [prediction.as_payload() for prediction in predictions]
    )
    evaluation = evaluate_predictions(predictions)
    artifact_payload = {
        "training_output_version": TRAINING_OUTPUT_VERSION,
        "dataset": {
            "dataset_id": dataset.dataset_id,
            "fingerprint": dataset.fingerprint,
            "dataset_schema_version": dataset.dataset_schema_version,
            "feature_catalog_version": dataset.feature_catalog_version,
            "feature_schema_version": dataset.feature_schema_version,
        },
        "model": model_payload,
        "model_fingerprint": model_fingerprint,
        "prediction_fingerprint": prediction_fingerprint,
        "evaluation": evaluation,
    }
    return TrainingOutput(
        model_payload=model_payload,
        model_fingerprint=model_fingerprint,
        predictions=predictions,
        prediction_fingerprint=prediction_fingerprint,
        evaluation=evaluation,
        artifact_payload=artifact_payload,
    )


def validate_training_output(
    dataset: FinalizedTrainingDataset,
    config: LogisticTrainingConfig,
    output: TrainingOutput,
) -> None:
    """Retrain deterministically before immutable persistence."""

    expected = train_finalized_dataset(dataset, config)
    checks = (
        (output.model_payload, expected.model_payload, "model payload"),
        (output.model_fingerprint, expected.model_fingerprint, "model fingerprint"),
        (output.predictions, expected.predictions, "predictions"),
        (
            output.prediction_fingerprint,
            expected.prediction_fingerprint,
            "prediction fingerprint",
        ),
        (output.evaluation, expected.evaluation, "evaluation"),
        (output.artifact_payload, expected.artifact_payload, "training output manifest"),
    )
    for actual, reproduced, field in checks:
        if actual != reproduced:
            raise TrainingContractError(f"{field} does not match deterministic retraining")
