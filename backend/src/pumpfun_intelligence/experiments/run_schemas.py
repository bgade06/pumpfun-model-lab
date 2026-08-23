"""HTTP contracts for training-run creation, inspection, and cancellation."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from pumpfun_intelligence.experiments.domain import TrainingRunStage, TrainingRunStatus
from pumpfun_intelligence.experiments.schemas import ExperimentSpec


class RunContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class TrainingRunCreateRequest(RunContract):
    client_request_id: UUID
    spec: ExperimentSpec


class TrainingRunCancelRequest(RunContract):
    reason: Optional[str] = Field(default=None, max_length=500)


class TrainingRunSummary(RunContract):
    id: UUID
    workspace_id: UUID
    client_request_id: UUID
    name: str
    status: TrainingRunStatus
    stage: TrainingRunStage
    progress: float
    spec_version: str
    feature_catalog_version: str
    feature_schema_version: str
    data_cutoff_at: datetime
    source_event_id_cutoff: int
    source_watermark_received_at: Optional[datetime]
    source_coverage_manifest: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]


class TrainingRunEventResponse(RunContract):
    id: int
    event_type: str
    from_status: Optional[TrainingRunStatus]
    to_status: TrainingRunStatus
    stage: TrainingRunStage
    actor: str
    message: Optional[str]
    details: dict[str, Any]
    created_at: datetime


class TrainingRunDetail(TrainingRunSummary):
    # Persisted versioned specs must remain readable after new request schemas ship.
    normalized_spec: dict[str, Any]
    dataset_summary: Optional[dict[str, Any]]
    error: Optional[dict[str, Any]]
    completion_contract_version: str
    attempt_count: int
    events: list[TrainingRunEventResponse] = Field(default_factory=list)


class TrainingRunListResponse(RunContract):
    items: list[TrainingRunSummary]
    total: int
