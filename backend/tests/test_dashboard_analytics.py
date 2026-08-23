"""Pure checks for explicit historical and forward dashboard semantics."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from pumpfun_intelligence.analytics.service import (
    _classification_diagnostics,
    _paper_outcomes,
)

NOW = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)


def _prediction(score: str, label: bool, partition: str = "test"):
    return SimpleNamespace(
        score=Decimal(score),
        fixed_label=label,
        partition=partition,
    )


def test_historical_curves_keep_partition_threshold_and_empty_buckets_explicit() -> None:
    diagnostics = _classification_diagnostics(
        [
            _prediction("0.9", True),
            _prediction("0.8", False),
            _prediction("0.2", True),
            _prediction("0.1", False),
        ],
        Decimal("0.5"),
    )

    assert diagnostics["roc_curve"]["partition"] == "test"
    assert diagnostics["roc_curve"]["undefined_reason"] is None
    assert diagnostics["confusion_matrix"]["threshold"] == "0.5"
    assert diagnostics["confusion_matrix"]["counts"] == {
        "true_positive": 1,
        "false_positive": 1,
        "true_negative": 1,
        "false_negative": 1,
    }
    empty = next(bucket for bucket in diagnostics["calibration"]["buckets"] if bucket["count"] == 0)
    assert empty["observed_rate"] is None
    assert empty["undefined_reason"] == "empty_bucket"


def test_single_class_historical_curves_report_why_they_are_undefined() -> None:
    diagnostics = _classification_diagnostics(
        [_prediction("0.9", True), _prediction("0.8", True)],
        Decimal("0.5"),
    )

    assert diagnostics["roc_curve"]["undefined_reason"] == "no_negative_labels"
    assert diagnostics["roc_curve"]["points"][-1]["false_positive_rate"] is None


def test_forward_outcomes_never_coerce_pending_or_censored_evidence_to_zero() -> None:
    run_id = uuid4()
    strategy_version_id = uuid4()
    artifact_id = uuid4()
    run = SimpleNamespace(
        id=run_id,
        name="Forward test",
        status="active",
        strategy_version_id=strategy_version_id,
        model_artifact_id=artifact_id,
        activation_event_id_cutoff=12,
        activated_at=NOW,
    )
    decision = SimpleNamespace(
        decision="rejected",
        rejection_reasons=["data_health_unavailable"],
        paper_position_id=None,
        score=Decimal("0.7"),
    )

    outcomes = _paper_outcomes(
        run,
        snapshots=[],
        positions=[],
        decisions=[decision],
        pending_candidate_count=2,
    )

    assert outcomes.evidence_kind == "forward_paper"
    assert outcomes.status == "incomplete"
    assert outcomes.summary["candidates"] == 3
    assert outcomes.summary["latest_equity_sol"] is None
    assert outcomes.expectancy["mean_realized_pnl_sol"] is None
    assert outcomes.expectancy["undefined_reason"] == "no_closed_positions"
    assert outcomes.censoring == {
        "open_position_count": 0,
        "pending_candidate_count": 2,
        "outcomes_final": False,
        "reason": "paper_run_not_stopped",
    }
