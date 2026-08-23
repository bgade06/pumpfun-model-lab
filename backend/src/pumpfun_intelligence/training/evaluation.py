"""Deterministic binary metrics over recorded artifact predictions."""

import math
from collections.abc import Sequence
from typing import Any

from pumpfun_intelligence.training.contracts import MetricValue, PredictionRecord

EVALUATION_VERSION = "binary_classification_metrics_v1"


def _defined(value: float) -> dict[str, str | None]:
    return MetricValue(value=value).as_payload()


def _undefined(reason: str) -> dict[str, str | None]:
    return MetricValue(value=None, undefined_reason=reason).as_payload()


def _empty_reason(labels: Sequence[bool]) -> str | None:
    if not labels:
        return "empty_partition"
    if not any(labels):
        return "no_positive_labels"
    if all(labels):
        return "no_negative_labels"
    return None


def roc_auc(labels: Sequence[bool], scores: Sequence[float]) -> MetricValue:
    """Compute tie-aware AUC in O(n log n) time."""

    if len(labels) != len(scores):
        raise ValueError("labels and scores must be aligned")
    reason = _empty_reason(labels)
    if reason is not None:
        return MetricValue(value=None, undefined_reason=reason)

    ordered = sorted(zip(scores, labels), key=lambda item: item[0])
    wins = 0.0
    negatives_before = 0
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][0] == ordered[index][0]:
            end += 1
        group = ordered[index:end]
        positives = sum(label for _, label in group)
        negatives = len(group) - positives
        wins += (positives * negatives_before) + (0.5 * positives * negatives)
        negatives_before += negatives
        index = end

    total_positives = sum(labels)
    total_negatives = len(labels) - total_positives
    return MetricValue(value=wins / (total_positives * total_negatives))


def average_precision(labels: Sequence[bool], scores: Sequence[float]) -> MetricValue:
    if len(labels) != len(scores):
        raise ValueError("labels and scores must be aligned")
    reason = _empty_reason(labels)
    if reason is not None:
        return MetricValue(value=None, undefined_reason=reason)

    ordered = sorted(zip(scores, labels), key=lambda item: item[0], reverse=True)
    total_positives = sum(labels)
    seen = true_positives = 0
    result = 0.0
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][0] == ordered[index][0]:
            end += 1
        group_positives = sum(label for _, label in ordered[index:end])
        seen += end - index
        true_positives += group_positives
        result += (group_positives / total_positives) * (true_positives / seen)
        index = end
    return MetricValue(value=result)


def _partition_metrics(predictions: Sequence[PredictionRecord]) -> dict[str, Any]:
    labels = [prediction.fixed_label for prediction in predictions]
    scores = [prediction.score for prediction in predictions]
    positives = sum(labels)
    negatives = len(labels) - positives
    true_positive = sum(
        prediction.predicted_label and prediction.fixed_label for prediction in predictions
    )
    false_positive = sum(
        prediction.predicted_label and not prediction.fixed_label for prediction in predictions
    )
    true_negative = sum(
        not prediction.predicted_label and not prediction.fixed_label for prediction in predictions
    )
    false_negative = sum(
        not prediction.predicted_label and prediction.fixed_label for prediction in predictions
    )

    if predictions:
        positive_rate = _defined(positives / len(predictions))
        accuracy = _defined((true_positive + true_negative) / len(predictions))
        brier = _defined(
            math.fsum((score - int(label)) ** 2 for score, label in zip(scores, labels))
            / len(predictions)
        )
        log_loss = _defined(
            math.fsum(
                max(prediction.logit, 0.0)
                - (prediction.logit * int(prediction.fixed_label))
                + math.log1p(math.exp(-abs(prediction.logit)))
                for prediction in predictions
            )
            / len(predictions)
        )
    else:
        positive_rate = accuracy = brier = log_loss = _undefined("empty_partition")

    predicted_positives = true_positive + false_positive
    precision = (
        _defined(true_positive / predicted_positives)
        if predicted_positives
        else _undefined("no_predicted_positives")
    )
    recall = _defined(true_positive / positives) if positives else _undefined("no_positive_labels")
    precision_value = true_positive / predicted_positives if predicted_positives else 0
    if predicted_positives and positives and precision_value:
        recall_value = true_positive / positives
        f1 = (
            _defined(2 * precision_value * recall_value / (precision_value + recall_value))
            if precision_value + recall_value
            else _undefined("zero_precision_and_recall")
        )
    elif predicted_positives and positives:
        f1 = _undefined("zero_precision_and_recall")
    elif not predicted_positives:
        f1 = _undefined("no_predicted_positives")
    else:
        f1 = _undefined("no_positive_labels")

    return {
        "rows": len(predictions),
        "positives": positives,
        "negatives": negatives,
        "positive_rate": positive_rate,
        "roc_auc": roc_auc(labels, scores).as_payload(),
        "average_precision": average_precision(labels, scores).as_payload(),
        "log_loss": log_loss,
        "brier_score": brier,
        "accuracy": accuracy,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "confusion_matrix": {
            "true_positive": true_positive,
            "false_positive": false_positive,
            "true_negative": true_negative,
            "false_negative": false_negative,
        },
    }


def evaluate_predictions(predictions: Sequence[PredictionRecord]) -> dict[str, Any]:
    partitions = {}
    for partition in ("train", "validation", "test"):
        partition_rows = [
            prediction for prediction in predictions if prediction.partition == partition
        ]
        partitions[partition] = _partition_metrics(partition_rows)
    return {
        "evaluation_version": EVALUATION_VERSION,
        "partitions": partitions,
    }
