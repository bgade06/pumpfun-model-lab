import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.training import (
    FeatureInput,
    FinalizedTrainingDataset,
    LogisticTrainingConfig,
    TrainingContractError,
    TrainingInputRow,
    supported_model_families,
    train_finalized_dataset,
    trainer_for,
    validate_training_output,
)
from pumpfun_intelligence.training.evaluation import evaluate_predictions, roc_auc
from pumpfun_intelligence.training.logistic import LogisticModel, vectorize_features

BASE = datetime(2026, 8, 1, tzinfo=timezone.utc)
SCHEMA = (
    FeatureInput(key="signal", value_type="number", nullable=True),
    FeatureInput(key="flag", value_type="boolean"),
)


def _row(
    index: int,
    *,
    partition: str,
    label: bool,
    signal: float | None,
    flag: bool,
) -> TrainingInputRow:
    return TrainingInputRow(
        dataset_row_id=index,
        row_hash=f"{index:064x}",
        mint=f"mint-{index}",
        launch_observed_at=BASE + timedelta(seconds=index),
        partition=partition,  # type: ignore[arg-type]
        fixed_label=label,
        feature_values={"flag": flag, "signal": signal},
    )


def _dataset(rows: tuple[TrainingInputRow, ...], *, finalized: bool = True):
    return FinalizedTrainingDataset(
        dataset_id="dataset-1",
        fingerprint="d" * 64,
        dataset_schema_version="training_dataset_v1",
        feature_catalog_version="feature_catalog_v2",
        feature_schema_version="causal_features_v1",
        selected_feature_keys=("signal", "flag"),
        feature_schema=SCHEMA,
        finalized_at=BASE if finalized else None,
        rows=rows,
    )


def _rows(*, validation_signal: float = 20.0) -> tuple[TrainingInputRow, ...]:
    return (
        _row(1, partition="train", label=False, signal=None, flag=False),
        _row(2, partition="train", label=True, signal=2.0, flag=True),
        _row(3, partition="train", label=False, signal=-1.0, flag=False),
        _row(4, partition="train", label=True, signal=3.0, flag=True),
        _row(
            5,
            partition="validation",
            label=True,
            signal=validation_signal,
            flag=True,
        ),
        _row(6, partition="validation", label=False, signal=-2.0, flag=False),
        _row(7, partition="test", label=True, signal=4.0, flag=True),
        _row(8, partition="test", label=False, signal=-3.0, flag=False),
    )


def test_training_is_order_stable_and_uses_dataset_feature_order() -> None:
    config = LogisticTrainingConfig(epochs=80)
    original = train_finalized_dataset(_dataset(_rows()), config)
    reordered = train_finalized_dataset(_dataset(tuple(reversed(_rows()))), config)

    assert original.artifact_payload == reordered.artifact_payload
    assert original.model_fingerprint == reordered.model_fingerprint
    assert [row.dataset_row_id for row in original.predictions] == list(range(1, 9))
    assert [item["key"] for item in original.model_payload["feature_schema"]] == [
        "signal",
        "flag",
    ]


def test_zero_imputation_and_standardization_use_training_rows_only() -> None:
    config = LogisticTrainingConfig(epochs=80)
    original = train_finalized_dataset(_dataset(_rows(validation_signal=20.0)), config)
    changed_validation = train_finalized_dataset(
        _dataset(_rows(validation_signal=2_000_000.0)),
        config,
    )

    preprocessing = original.model_payload["preprocessing"]
    assert float.fromhex(preprocessing["means_hex"][0]) == 1.0
    assert original.model_payload == changed_validation.model_payload
    assert original.model_fingerprint == changed_validation.model_fingerprint
    assert original.prediction_fingerprint != changed_validation.prediction_fingerprint


def test_predictions_are_created_from_the_exact_serialized_model() -> None:
    output = train_finalized_dataset(
        _dataset(_rows()),
        LogisticTrainingConfig(epochs=80, decision_threshold=0.6),
    )
    restored = LogisticModel.from_payload(output.model_payload)
    by_id = {row.dataset_row_id: row for row in _rows()}

    for prediction in output.predictions:
        source = by_id[prediction.dataset_row_id]
        assert restored.predict_logit(source.feature_values).hex() == prediction.logit_hex
        assert restored.predict_score(source.feature_values).hex() == prediction.score_hex
        assert prediction.predicted_label is (prediction.score >= 0.6)
    assert restored.to_payload() == output.model_payload
    json.dumps(output.artifact_payload, allow_nan=False)


def test_balanced_and_unweighted_class_weights_are_resolved_from_train_only() -> None:
    rows = (
        _row(1, partition="train", label=True, signal=2.0, flag=True),
        _row(2, partition="train", label=False, signal=-1.0, flag=False),
        _row(3, partition="train", label=False, signal=-2.0, flag=False),
        _row(4, partition="train", label=False, signal=-3.0, flag=False),
        _row(5, partition="test", label=True, signal=3.0, flag=True),
    )
    balanced = train_finalized_dataset(
        _dataset(rows),
        LogisticTrainingConfig(epochs=50, class_weighting="balanced"),
    )
    unweighted = train_finalized_dataset(
        _dataset(rows),
        LogisticTrainingConfig(epochs=50, class_weighting="none"),
    )

    balanced_weights = balanced.model_payload["resolved_class_weights"]
    assert float.fromhex(balanced_weights["positive_hex"]) == 2.0
    assert float.fromhex(balanced_weights["negative_hex"]) == pytest.approx(2 / 3)
    assert unweighted.model_payload["resolved_class_weights"] == {
        "negative_hex": (1.0).hex(),
        "positive_hex": (1.0).hex(),
    }


def test_supported_hyperparameters_are_persisted_and_change_the_fit() -> None:
    unregularized = train_finalized_dataset(
        _dataset(_rows()),
        LogisticTrainingConfig(epochs=50, learning_rate=0.1, l2=0),
    )
    regularized = train_finalized_dataset(
        _dataset(_rows()),
        LogisticTrainingConfig(epochs=50, learning_rate=0.1, l2=1),
    )

    hyperparameters = regularized.model_payload["hyperparameters"]
    assert hyperparameters["epochs"] == 50
    assert float.fromhex(hyperparameters["learning_rate_hex"]) == 0.1
    assert float.fromhex(hyperparameters["l2_hex"]) == 1
    plain_coefficients = [
        abs(float.fromhex(value))
        for value in unregularized.model_payload["parameters"]["coefficients_hex"]
    ]
    regularized_coefficients = [
        abs(float.fromhex(value))
        for value in regularized.model_payload["parameters"]["coefficients_hex"]
    ]
    assert sum(regularized_coefficients) < sum(plain_coefficients)


def test_vectorization_is_strict_and_never_uses_mapping_order() -> None:
    schema = (
        FeatureInput("second", "number"),
        FeatureInput("first", "number", nullable=True),
        FeatureInput("enabled", "boolean"),
    )

    assert vectorize_features({"first": None, "enabled": True, "second": 2}, schema) == (
        2.0,
        0.0,
        1.0,
    )
    with pytest.raises(TrainingContractError):
        vectorize_features({"first": 1, "second": 2}, schema)
    with pytest.raises(TrainingContractError):
        vectorize_features({"first": 1, "second": float("nan"), "enabled": True}, schema)
    with pytest.raises(TrainingContractError):
        vectorize_features({"first": 1, "second": 2, "enabled": 1}, schema)


def test_train_partition_requires_both_classes() -> None:
    rows = (
        _row(1, partition="train", label=False, signal=-1.0, flag=False),
        _row(2, partition="train", label=False, signal=-2.0, flag=False),
        _row(3, partition="test", label=True, signal=2.0, flag=True),
    )

    with pytest.raises(TrainingContractError, match="both label classes"):
        train_finalized_dataset(_dataset(rows), LogisticTrainingConfig(epochs=50))


def test_unfinalized_datasets_and_excluded_rows_are_rejected() -> None:
    with pytest.raises(TrainingContractError, match="must be finalized"):
        _dataset(_rows(), finalized=False)
    with pytest.raises(TrainingContractError, match="included rows only"):
        TrainingInputRow(
            dataset_row_id=1,
            row_hash="a" * 64,
            mint="excluded",
            launch_observed_at=BASE,
            partition="train",
            fixed_label=False,
            feature_values={"signal": 0, "flag": False},
            disposition="excluded",  # type: ignore[arg-type]
        )


def test_auc_handles_ties_and_reports_one_class_partitions_explicitly() -> None:
    metric = roc_auc(
        [False, True, False, True],
        [0.1, 0.5, 0.5, 0.9],
    )
    assert metric.value == 0.875
    assert metric.undefined_reason is None
    assert roc_auc([False, False], [0.1, 0.2]).undefined_reason == "no_positive_labels"
    assert roc_auc([], []).undefined_reason == "empty_partition"


def test_evaluation_keeps_undefined_metrics_distinct_from_zero() -> None:
    output = train_finalized_dataset(
        _dataset(
            (
                _row(1, partition="train", label=False, signal=-1.0, flag=False),
                _row(2, partition="train", label=True, signal=1.0, flag=True),
                _row(3, partition="test", label=False, signal=-2.0, flag=False),
            )
        ),
        LogisticTrainingConfig(epochs=50),
    )

    evaluation = evaluate_predictions(output.predictions)
    assert evaluation["partitions"]["validation"]["roc_auc"] == {
        "value_hex": None,
        "undefined_reason": "empty_partition",
    }
    assert evaluation["partitions"]["test"]["roc_auc"] == {
        "value_hex": None,
        "undefined_reason": "no_positive_labels",
    }


def test_model_registry_is_closed_to_supported_code_owned_trainers() -> None:
    assert supported_model_families() == ("logistic_regression",)
    assert trainer_for("logistic_regression").family == "logistic_regression"
    with pytest.raises(TrainingContractError, match="unsupported model family"):
        trainer_for("user.module:trainer")


def test_output_validation_recomputes_predictions_metrics_and_fingerprints() -> None:
    dataset = _dataset(_rows())
    config = LogisticTrainingConfig(epochs=50)
    output = train_finalized_dataset(dataset, config)
    validate_training_output(dataset, config, output)

    corruptions = (
        replace(output, model_fingerprint="0" * 64),
        replace(
            output,
            predictions=(
                replace(output.predictions[0], prediction_hash="0" * 64),
                *output.predictions[1:],
            ),
        ),
        replace(output, evaluation={"evaluation_version": "forged", "partitions": {}}),
    )
    for corrupted in corruptions:
        with pytest.raises(TrainingContractError):
            validate_training_output(dataset, config, corrupted)


def test_output_validation_rejects_self_consistent_forged_training_metadata() -> None:
    dataset = _dataset(_rows())
    config = LogisticTrainingConfig(epochs=50)
    output = train_finalized_dataset(dataset, config)
    forged_model = deepcopy(output.model_payload)
    forged_model["training_summary"]["final_objective_hex"] = (0.0).hex()
    forged_fingerprint = fingerprint_json(forged_model)
    forged_manifest = deepcopy(output.artifact_payload)
    forged_manifest["model"] = forged_model
    forged_manifest["model_fingerprint"] = forged_fingerprint
    forged = replace(
        output,
        model_payload=forged_model,
        model_fingerprint=forged_fingerprint,
        artifact_payload=forged_manifest,
    )

    with pytest.raises(TrainingContractError, match="deterministic retraining"):
        validate_training_output(dataset, config, forged)
