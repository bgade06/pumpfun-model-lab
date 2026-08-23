"""Versioned read contracts for dashboard analytics."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class AnalyticsContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArtifactDiagnosticsResponse(AnalyticsContract):
    schema_version: str
    evidence_kind: str
    identity: dict[str, Any]
    status: str
    dataset_health: dict[str, Any]
    roc_curve: dict[str, Any]
    precision_recall_curve: dict[str, Any]
    calibration: dict[str, Any]
    lift: dict[str, Any]
    confusion_matrix: dict[str, Any]
    feature_effects: dict[str, Any]


class PaperOutcomesResponse(AnalyticsContract):
    schema_version: str
    evidence_kind: str
    identity: dict[str, Any]
    status: str
    summary: dict[str, Any]
    equity_curve: list[dict[str, Any]]
    drawdown_curve: list[dict[str, Any]]
    exposure_curve: list[dict[str, Any]]
    fee_curve: list[dict[str, Any]]
    expectancy: dict[str, Any]
    score_buckets: list[dict[str, Any]]
    rejection_reasons: list[dict[str, Any]]
    censoring: dict[str, Any]


class PaperDecisionDrilldownResponse(AnalyticsContract):
    schema_version: str
    evidence_kind: str
    identity: dict[str, Any]
    candidate: dict[str, Any]
    decision: dict[str, Any]
    position: dict[str, Any] | None
    fills: list[dict[str, Any]]


class PaperRunComparisonResponse(AnalyticsContract):
    schema_version: str
    evidence_kind: str
    items: list[PaperOutcomesResponse]
