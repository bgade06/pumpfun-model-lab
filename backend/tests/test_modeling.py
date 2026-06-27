from datetime import datetime, timedelta, timezone

from pumpfun_intelligence.modeling import (
    TrainingRow,
    dataset_readiness,
    extract_features,
    lift_by_bucket,
    roc_auc,
    train_expected_return_model,
    train_and_evaluate_graduation_model,
    train_graduation_model,
)

BASE = datetime(2026, 6, 20, tzinfo=timezone.utc)


def _row(index: int, positive: bool) -> TrainingRow:
    # Separable signal: graduating tokens show real trade activity.
    features = {
        "trade_count": 60 if positive else 4,
        "net_sol_flow": 12.0 if positive else -1.0,
        "estimated_holders": 45 if positive else 5,
        "data_completeness": 1.0 if positive else 0.3,
    }
    return TrainingRow(
        mint=f"mint-{index}",
        features=extract_features(features),
        label=1 if positive else 0,
        computed_at=BASE + timedelta(seconds=index),
    )


def test_dataset_readiness_reports_blockers() -> None:
    result = dataset_readiness(
        total_tokens=300,
        positive_labels=12,
        negative_labels=100,
        feature_rows=250,
    )

    assert result["ready_for_training"] is False
    assert set(result["blockers"]) == {
        "labeled_tokens",
        "positive_labels",
        "negative_labels",
        "feature_rows",
        "feature_schema",
    }
    assert result["split_strategy"] == "chronological"


def test_dataset_readiness_requires_balanced_labels_and_features() -> None:
    result = dataset_readiness(
        total_tokens=1500,
        positive_labels=100,
        negative_labels=900,
        feature_rows=5000,
        feature_schema_complete=True,
    )

    assert result["ready_for_training"] is True
    assert result["label_coverage"] == 2 / 3
    assert result["observed_positive_rate"] == 0.1


def test_structural_rows_do_not_satisfy_feature_schema_gate() -> None:
    result = dataset_readiness(
        total_tokens=1500,
        positive_labels=100,
        negative_labels=900,
        feature_rows=5000,
    )

    assert result["ready_for_training"] is False
    assert result["blockers"] == ["feature_schema"]


def test_extract_features_handles_missing_and_bool() -> None:
    vector = extract_features(
        {"trade_count": 10, "metadata_present": True, "creator_sold": False}
    )
    # 15 numeric + 4 bool columns.
    assert len(vector) == 19
    assert vector[4] == 10.0  # trade_count position
    assert all(isinstance(v, float) for v in vector)


def test_roc_auc_ranking() -> None:
    assert roc_auc([1, 0], [0.9, 0.1]) == 1.0
    assert roc_auc([1, 0], [0.1, 0.9]) == 0.0
    assert roc_auc([1, 1], [0.5, 0.6]) is None  # no negatives


def test_lift_top_bucket_beats_base_on_separable_scores() -> None:
    labels = [1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
    scores = [0.95, 0.92, 0.9, 0.4, 0.3, 0.2, 0.15, 0.1, 0.05, 0.01]
    buckets = lift_by_bucket(labels, scores, buckets=5)
    assert buckets[0]["graduation_rate"] == 1.0
    assert buckets[0]["lift_vs_base"] > 1


def test_baseline_model_separates_and_lifts() -> None:
    rows = [_row(i, positive=(i % 4 == 0)) for i in range(240)]

    report = train_and_evaluate_graduation_model(rows)

    assert report["status"] == "trained"
    assert report["test_auc"] is not None and report["test_auc"] >= 0.9
    assert report["top_bucket_lift_vs_base"] > 1
    assert report["top_features"]


def test_train_graduation_model_scores_separable_rows() -> None:
    rows = [_row(i, positive=(i % 4 == 0)) for i in range(240)]

    model = train_graduation_model(rows)

    assert model is not None
    positive = extract_features(
        {
            "trade_count": 80,
            "net_sol_flow": 20.0,
            "estimated_holders": 60,
            "data_completeness": 1.0,
        }
    )
    negative = extract_features(
        {
            "trade_count": 2,
            "net_sol_flow": -2.0,
            "estimated_holders": 3,
            "data_completeness": 0.3,
        }
    )
    assert model.predict_proba(positive) > model.predict_proba(negative)


def test_train_expected_return_model_scores_separable_rows() -> None:
    rows = [_row(i, positive=(i % 4 == 0)) for i in range(240)]

    model = train_expected_return_model(rows)

    assert model is not None
    positive = extract_features(
        {
            "trade_count": 80,
            "net_sol_flow": 20.0,
            "estimated_holders": 60,
            "data_completeness": 1.0,
        }
    )
    negative = extract_features(
        {
            "trade_count": 2,
            "net_sol_flow": -2.0,
            "estimated_holders": 3,
            "data_completeness": 0.3,
        }
    )
    assert model.predict_proba(positive) > model.predict_proba(negative)


def test_no_positives_in_train_reports_insufficient_signal() -> None:
    # Positives only appear at the very end -> chronological train split has none.
    rows = [_row(i, positive=(i >= 230)) for i in range(240)]

    report = train_and_evaluate_graduation_model(rows)

    assert report["status"] == "insufficient_signal"
