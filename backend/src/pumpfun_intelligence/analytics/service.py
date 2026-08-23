"""Deterministic dashboard projections over immutable evidence."""

import math
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.analytics.schemas import (
    ArtifactDiagnosticsResponse,
    PaperDecisionDrilldownResponse,
    PaperOutcomesResponse,
    PaperRunComparisonResponse,
)
from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    ModelArtifact,
    ModelPrediction,
    PaperCandidate,
    PaperDecision,
    PaperEquitySnapshot,
    PaperFill,
    PaperFillCost,
    PaperOrder,
    PaperPosition,
    PaperRun,
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.experiments.fingerprint import canonicalize

ANALYTICS_SCHEMA_VERSION = "dashboard_analytics_v1"


class AnalyticsNotFoundError(LookupError):
    pass


class DashboardAnalyticsService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id

    async def artifact_diagnostics(self, artifact_id: UUID) -> ArtifactDiagnosticsResponse:
        artifact = await self.session.scalar(
            select(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(
                ModelArtifact.id == artifact_id,
                TrainingRun.workspace_id == self.workspace_id,
            )
        )
        if artifact is None or artifact.finalized_at is None:
            raise AnalyticsNotFoundError(str(artifact_id))
        dataset = await self.session.get(TrainingDataset, artifact.training_dataset_id)
        if dataset is None or dataset.finalized_at is None:
            raise AnalyticsNotFoundError(str(artifact.training_dataset_id))
        rows = list(
            (
                await self.session.scalars(
                    select(TrainingDatasetRow)
                    .where(TrainingDatasetRow.training_dataset_id == dataset.id)
                    .order_by(TrainingDatasetRow.launch_observed_at, TrainingDatasetRow.id)
                )
            ).all()
        )
        predictions = list(
            (
                await self.session.scalars(
                    select(ModelPrediction)
                    .where(ModelPrediction.model_artifact_id == artifact.id)
                    .order_by(ModelPrediction.partition, ModelPrediction.score.desc())
                )
            ).all()
        )
        diagnostics = _classification_diagnostics(predictions, artifact.decision_threshold)
        return ArtifactDiagnosticsResponse(
            schema_version=ANALYTICS_SCHEMA_VERSION,
            evidence_kind="historical_evaluation",
            identity={
                "training_run_id": str(artifact.training_run_id),
                "training_dataset_id": str(dataset.id),
                "model_artifact_id": str(artifact.id),
                "strategy_version_id": None,
                "data_cutoff_at": dataset.data_cutoff_at,
                "source_event_id_cutoff": dataset.source_event_id_cutoff,
                "dataset_fingerprint": dataset.fingerprint,
                "artifact_fingerprint": artifact.artifact_fingerprint,
            },
            status="complete" if predictions else "empty",
            dataset_health=_dataset_health(dataset, rows),
            roc_curve=diagnostics["roc_curve"],
            precision_recall_curve=diagnostics["precision_recall_curve"],
            calibration=diagnostics["calibration"],
            lift=diagnostics["lift"],
            confusion_matrix=diagnostics["confusion_matrix"],
            feature_effects=_feature_effects(artifact),
        )

    async def paper_outcomes(self, paper_run_id: UUID) -> PaperOutcomesResponse:
        run = await self.session.scalar(
            select(PaperRun).where(
                PaperRun.id == paper_run_id,
                PaperRun.workspace_id == self.workspace_id,
            )
        )
        if run is None:
            raise AnalyticsNotFoundError(str(paper_run_id))
        snapshots = list(
            (
                await self.session.scalars(
                    select(PaperEquitySnapshot)
                    .where(PaperEquitySnapshot.paper_run_id == paper_run_id)
                    .order_by(PaperEquitySnapshot.sequence)
                )
            ).all()
        )
        positions = list(
            (
                await self.session.scalars(
                    select(PaperPosition)
                    .where(PaperPosition.paper_run_id == paper_run_id)
                    .order_by(PaperPosition.opened_at, PaperPosition.id)
                )
            ).all()
        )
        decisions = list(
            (
                await self.session.scalars(
                    select(PaperDecision)
                    .where(PaperDecision.paper_run_id == paper_run_id)
                    .order_by(PaperDecision.decided_at, PaperDecision.id)
                )
            ).all()
        )
        candidate_count = await self.session.scalar(
            select(func.count())
            .select_from(PaperCandidate)
            .where(PaperCandidate.paper_run_id == paper_run_id)
        )
        pending_count = max(0, int(candidate_count or 0) - len(decisions))
        return _paper_outcomes(
            run,
            snapshots,
            positions,
            decisions,
            pending_candidate_count=pending_count,
        )

    async def decision_drilldown(
        self,
        paper_run_id: UUID,
        decision_id: UUID,
    ) -> PaperDecisionDrilldownResponse:
        run = await self.session.scalar(
            select(PaperRun.id).where(
                PaperRun.id == paper_run_id,
                PaperRun.workspace_id == self.workspace_id,
            )
        )
        if run is None:
            raise AnalyticsNotFoundError(str(paper_run_id))
        decision = await self.session.scalar(
            select(PaperDecision).where(
                PaperDecision.id == decision_id,
                PaperDecision.paper_run_id == paper_run_id,
            )
        )
        if decision is None:
            raise AnalyticsNotFoundError(str(decision_id))
        candidate = await self.session.get(PaperCandidate, decision.paper_candidate_id)
        if candidate is None:
            raise AnalyticsNotFoundError(str(decision.paper_candidate_id))
        position = (
            await self.session.get(PaperPosition, decision.paper_position_id)
            if decision.paper_position_id
            else None
        )
        fill_rows = (
            list(
                (
                    await self.session.scalars(
                        select(PaperFill)
                        .where(PaperFill.paper_position_id == decision.paper_position_id)
                        .order_by(PaperFill.occurred_at, PaperFill.id)
                    )
                ).all()
            )
            if decision.paper_position_id
            else []
        )
        fills = []
        for fill in fill_rows:
            order = await self.session.get(PaperOrder, fill.paper_order_id)
            costs = list(
                (
                    await self.session.scalars(
                        select(PaperFillCost).where(PaperFillCost.paper_fill_id == fill.id)
                    )
                ).all()
            )
            fills.append(
                {
                    **_columns(fill),
                    "reason": order.reason if order else None,
                    "costs": [_columns(cost) for cost in costs],
                }
            )
        return PaperDecisionDrilldownResponse(
            schema_version=ANALYTICS_SCHEMA_VERSION,
            evidence_kind="forward_paper",
            identity={
                "paper_run_id": str(paper_run_id),
                "strategy_version_id": str(decision.strategy_version_id),
                "model_artifact_id": str(decision.model_artifact_id),
                "decision_id": str(decision.id),
                "feature_event_id_cutoff": decision.feature_event_id_cutoff,
            },
            candidate=_columns(candidate),
            decision=_columns(decision),
            position=_columns(position) if position else None,
            fills=fills,
        )

    async def compare_paper_runs(
        self,
        paper_run_ids: list[UUID],
    ) -> PaperRunComparisonResponse:
        if len(set(paper_run_ids)) != len(paper_run_ids):
            raise ValueError("paper run comparison IDs must be unique")
        items = [await self.paper_outcomes(run_id) for run_id in paper_run_ids]
        return PaperRunComparisonResponse(
            schema_version=ANALYTICS_SCHEMA_VERSION,
            evidence_kind="forward_paper_comparison",
            items=items,
        )


def _dataset_health(dataset: TrainingDataset, rows: list[TrainingDatasetRow]) -> dict[str, Any]:
    missing = Counter(key for row in rows for key in row.missing_feature_keys)
    completeness = [row.data_completeness for row in rows]
    cohorts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"candidates": 0, "included": 0, "positive": 0}
    )
    for row in rows:
        cohort = cohorts[row.launch_observed_at.date().isoformat()]
        cohort["candidates"] += 1
        cohort["included"] += row.disposition == "included"
        cohort["positive"] += row.fixed_label is True and row.disposition == "included"
    return canonicalize(
        {
            "counts": {
                "candidates": dataset.candidate_count,
                "included": dataset.included_count,
                "excluded": dataset.excluded_count,
                "positives": dataset.positive_count,
                "negatives": dataset.negative_count,
            },
            "class_balance": {
                "positive_rate": (
                    Decimal(dataset.positive_count) / dataset.included_count
                    if dataset.included_count
                    else None
                ),
                "undefined_reason": None if dataset.included_count else "no_included_rows",
            },
            "completeness": {
                "mean": sum(completeness, Decimal(0)) / len(completeness) if completeness else None,
                "minimum": min(completeness) if completeness else None,
                "maximum": max(completeness) if completeness else None,
                "undefined_reason": None if completeness else "no_candidates",
            },
            "missingness": [
                {
                    "feature_key": key,
                    "missing_count": missing.get(key, 0),
                    "missing_rate": (Decimal(missing.get(key, 0)) / len(rows) if rows else None),
                }
                for key in dataset.selected_feature_keys
            ],
            "exclusions": dataset.exclusion_summary,
            "partitions": dataset.partition_summary,
            "cohorts": [dict(date=date, **values) for date, values in sorted(cohorts.items())],
        }
    )


def _classification_diagnostics(
    predictions: list[ModelPrediction],
    threshold: Decimal,
) -> dict[str, Any]:
    # Test evidence is primary; validation is the explicit fallback for tiny fixtures.
    selected_partition = "test"
    rows = [row for row in predictions if row.partition == selected_partition]
    if not rows:
        selected_partition = "validation"
        rows = [row for row in predictions if row.partition == selected_partition]
    labels = [bool(row.fixed_label) for row in rows]
    scores = [float(row.score) for row in rows]
    positives = sum(labels)
    negatives = len(labels) - positives
    curve_reason = (
        "empty_partition"
        if not rows
        else "no_positive_labels"
        if not positives
        else "no_negative_labels"
        if not negatives
        else None
    )
    grouped = []
    for score in sorted(set(scores), reverse=True):
        grouped.append((score, [label for value, label in zip(scores, labels) if value == score]))
    tp = fp = 0
    roc_points = [{"threshold": None, "false_positive_rate": 0, "true_positive_rate": 0}]
    pr_points = [{"threshold": None, "recall": 0, "precision": 1}]
    for score, group_labels in grouped:
        tp += sum(group_labels)
        fp += len(group_labels) - sum(group_labels)
        roc_points.append(
            {
                "threshold": score,
                "false_positive_rate": fp / negatives if negatives else None,
                "true_positive_rate": tp / positives if positives else None,
            }
        )
        pr_points.append(
            {
                "threshold": score,
                "recall": tp / positives if positives else None,
                "precision": tp / (tp + fp) if tp + fp else None,
            }
        )

    bins: dict[int, list[tuple[float, bool]]] = defaultdict(list)
    for score, label in zip(scores, labels):
        bins[min(int(score * 10), 9)].append((score, label))
    calibration = []
    for index in range(10):
        bucket = bins[index]
        calibration.append(
            {
                "lower": index / 10,
                "upper": (index + 1) / 10,
                "count": len(bucket),
                "mean_score": sum(score for score, _ in bucket) / len(bucket) if bucket else None,
                "observed_rate": sum(label for _, label in bucket) / len(bucket)
                if bucket
                else None,
                "undefined_reason": None if bucket else "empty_bucket",
            }
        )
    base_rate = positives / len(rows) if rows else None
    lift = [
        {
            **bucket,
            "lift": (
                bucket["observed_rate"] / base_rate
                if bucket["observed_rate"] is not None and base_rate
                else None
            ),
            "undefined_reason": (
                "no_rows_or_positives" if base_rate in (None, 0) else bucket["undefined_reason"]
            ),
        }
        for bucket in reversed(calibration)
    ]
    predicted = [score >= float(threshold) for score in scores]
    confusion = {
        "true_positive": sum(p and y for p, y in zip(predicted, labels)),
        "false_positive": sum(p and not y for p, y in zip(predicted, labels)),
        "true_negative": sum(not p and not y for p, y in zip(predicted, labels)),
        "false_negative": sum(not p and y for p, y in zip(predicted, labels)),
    }
    return {
        "roc_curve": {
            "partition": selected_partition,
            "points": roc_points,
            "undefined_reason": curve_reason,
        },
        "precision_recall_curve": {
            "partition": selected_partition,
            "points": pr_points,
            "undefined_reason": curve_reason,
        },
        "calibration": {
            "partition": selected_partition,
            "calibrated_probability": False,
            "buckets": calibration,
            "undefined_reason": "diagnostic_only_uncalibrated_scores",
        },
        "lift": {
            "partition": selected_partition,
            "base_rate": base_rate,
            "buckets": lift,
            "undefined_reason": None if base_rate else "no_rows_or_positives",
        },
        "confusion_matrix": {
            "partition": selected_partition,
            "threshold": str(threshold),
            "counts": confusion,
            "undefined_reason": None if rows else "empty_partition",
        },
    }


def _feature_effects(artifact: ModelArtifact) -> dict[str, Any]:
    model = artifact.model_payload
    schema = model.get("feature_schema", [])
    coefficients = model.get("parameters", {}).get("coefficients_hex", [])
    effects = []
    for feature, encoded in zip(schema, coefficients):
        coefficient = float.fromhex(encoded)
        effects.append(
            {
                "feature_key": feature["key"],
                "value_type": feature["value_type"],
                "standardized_coefficient": coefficient,
                "odds_ratio_per_standard_deviation": (
                    math.exp(coefficient) if abs(coefficient) < 700 else None
                ),
                "direction": (
                    "positive" if coefficient > 0 else "negative" if coefficient < 0 else "flat"
                ),
            }
        )
    return {
        "method": "standardized_logistic_coefficient",
        "causal_effect": False,
        "items": effects,
        "undefined_reason": None if effects else "artifact_has_no_features",
    }


def _paper_outcomes(
    run: PaperRun,
    snapshots: list[PaperEquitySnapshot],
    positions: list[PaperPosition],
    decisions: list[PaperDecision],
    *,
    pending_candidate_count: int,
) -> PaperOutcomesResponse:
    equity = [_snapshot_point(row, "equity_sol") for row in snapshots]
    exposure = [_snapshot_point(row, "gross_exposure_sol") for row in snapshots]
    fees = [_snapshot_point(row, "cumulative_costs_sol") for row in snapshots]
    drawdown = []
    peak: Decimal | None = None
    for row in snapshots:
        peak = row.equity_sol if peak is None else max(peak, row.equity_sol)
        amount = peak - row.equity_sol
        drawdown.append(
            canonicalize(
                {
                    "sequence": row.sequence,
                    "observed_at": row.observed_at,
                    "drawdown_sol": amount,
                    "drawdown_fraction": amount / peak if peak > 0 else None,
                }
            )
        )
    closed = [position for position in positions if position.status == "closed"]
    pnl_values = [position.realized_pnl_sol for position in closed]
    entered = [decision for decision in decisions if decision.decision == "entered"]
    rejected = [decision for decision in decisions if decision.decision == "rejected"]
    by_position = {position.id: position for position in positions}
    reason_counts = Counter(
        reason for decision in rejected for reason in decision.rejection_reasons
    )
    outcome_status = (
        "empty"
        if not decisions and not snapshots
        else "incomplete"
        if run.status != "stopped"
        else "complete"
    )
    return PaperOutcomesResponse(
        schema_version=ANALYTICS_SCHEMA_VERSION,
        evidence_kind="forward_paper",
        identity=canonicalize(
            {
                "paper_run_id": run.id,
                "strategy_version_id": run.strategy_version_id,
                "model_artifact_id": run.model_artifact_id,
                "activation_event_id_cutoff": run.activation_event_id_cutoff,
                "activated_at": run.activated_at,
            }
        ),
        status=outcome_status,
        summary=canonicalize(
            {
                "run_name": run.name,
                "run_status": run.status,
                "candidates": len(decisions) + pending_candidate_count,
                "pending_candidates": pending_candidate_count,
                "entries": len(entered),
                "rejections": len(rejected),
                "open_positions": sum(position.status == "open" for position in positions),
                "closed_positions": len(closed),
                "latest_equity_sol": snapshots[-1].equity_sol if snapshots else None,
                "latest_exposure_sol": snapshots[-1].gross_exposure_sol if snapshots else None,
                "cumulative_costs_sol": snapshots[-1].cumulative_costs_sol if snapshots else None,
            }
        ),
        equity_curve=equity,
        drawdown_curve=drawdown,
        exposure_curve=exposure,
        fee_curve=fees,
        expectancy=canonicalize(
            {
                "closed_positions": len(closed),
                "wins": sum(value > 0 for value in pnl_values),
                "win_rate": sum(value > 0 for value in pnl_values) / len(pnl_values)
                if pnl_values
                else None,
                "mean_realized_pnl_sol": sum(pnl_values, Decimal(0)) / len(pnl_values)
                if pnl_values
                else None,
                "total_realized_pnl_sol": sum(pnl_values, Decimal(0)),
                "undefined_reason": None if pnl_values else "no_closed_positions",
            }
        ),
        score_buckets=_paper_score_buckets(decisions, by_position),
        rejection_reasons=[
            {"code": code, "count": count}
            for code, count in sorted(reason_counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        censoring={
            "open_position_count": sum(position.status == "open" for position in positions),
            "pending_candidate_count": pending_candidate_count,
            "outcomes_final": run.status == "stopped",
            "reason": None if run.status == "stopped" else "paper_run_not_stopped",
        },
    )


def _paper_score_buckets(
    decisions: list[PaperDecision],
    positions: dict[UUID, PaperPosition],
) -> list[dict[str, Any]]:
    buckets: dict[int, list[PaperDecision]] = defaultdict(list)
    for decision in decisions:
        buckets[min(int(decision.score * 10), 9)].append(decision)
    items = []
    for index in range(10):
        rows = buckets[index]
        entered = [row for row in rows if row.paper_position_id]
        closed = [
            positions[row.paper_position_id]
            for row in entered
            if positions.get(row.paper_position_id)
            and positions[row.paper_position_id].status == "closed"
        ]
        items.append(
            canonicalize(
                {
                    "lower": Decimal(index) / 10,
                    "upper": Decimal(index + 1) / 10,
                    "candidates": len(rows),
                    "entries": len(entered),
                    "entry_rate": Decimal(len(entered)) / len(rows) if rows else None,
                    "closed_positions": len(closed),
                    "mean_realized_pnl_sol": sum(
                        (position.realized_pnl_sol for position in closed), Decimal(0)
                    )
                    / len(closed)
                    if closed
                    else None,
                    "undefined_reason": None if rows else "empty_bucket",
                }
            )
        )
    return items


def _snapshot_point(row: PaperEquitySnapshot, field: str) -> dict[str, Any]:
    return canonicalize(
        {
            "sequence": row.sequence,
            "observed_at": row.observed_at,
            "source_event_id_cutoff": row.source_event_id_cutoff,
            "value_sol": getattr(row, field),
        }
    )


def _columns(row: Any) -> dict[str, Any]:
    return canonicalize(
        {column.name: getattr(row, column.name) for column in row.__table__.columns}
    )
