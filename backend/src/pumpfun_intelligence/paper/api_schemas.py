"""HTTP contracts for immutable strategy families and versions."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from pumpfun_intelligence.paper.contracts import PaperStrategySpec


class StrategyApiContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class StrategyCreateRequest(StrategyApiContract):
    client_request_id: UUID
    spec: PaperStrategySpec


class StrategyVersionCreateRequest(StrategyApiContract):
    client_request_id: UUID
    spec: PaperStrategySpec


class StrategySummary(StrategyApiContract):
    id: UUID
    workspace_id: UUID
    client_request_id: UUID
    name: str
    created_at: datetime


class StrategyVersionDetail(StrategyApiContract):
    id: UUID
    strategy_id: UUID
    workspace_id: UUID
    client_request_id: UUID
    version: int
    model_artifact_id: UUID
    strategy_schema_version: str
    feature_catalog_version: str
    feature_schema_version: str
    normalized_spec: dict[str, Any]
    spec_hash: str
    version_fingerprint: str
    created_at: datetime


class StrategyCreateResponse(StrategyApiContract):
    strategy: StrategySummary
    version: StrategyVersionDetail


class StrategyListResponse(StrategyApiContract):
    items: list[StrategySummary]
    total: int


class StrategyVersionListResponse(StrategyApiContract):
    items: list[StrategyVersionDetail]
    total: int


class PaperRunCreateRequest(StrategyApiContract):
    client_request_id: UUID
    name: str
    strategy_version_id: UUID
    initial_cash_sol: Decimal


class PaperRunAccountResponse(StrategyApiContract):
    id: UUID
    paper_run_id: UUID
    base_currency: str
    initial_cash_sol: Decimal
    created_at: datetime


class PaperRunDetail(StrategyApiContract):
    id: UUID
    workspace_id: UUID
    client_request_id: UUID
    name: str
    strategy_id: UUID
    strategy_version_id: UUID
    model_artifact_id: UUID
    run_schema_version: str
    status: str
    activation_event_id_cutoff: int | None
    activated_at: datetime | None
    paused_at: datetime | None
    stopped_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaperRunCreateResponse(StrategyApiContract):
    run: PaperRunDetail
    account: PaperRunAccountResponse


class PaperRunListResponse(StrategyApiContract):
    items: list[PaperRunDetail]
    total: int


class PaperRunCommandRequest(StrategyApiContract):
    message: str | None = None


class PaperRunEventResponse(StrategyApiContract):
    id: int
    paper_run_id: UUID
    event_type: str
    from_status: str | None
    to_status: str
    actor: str
    message: str | None
    details: dict[str, Any]
    created_at: datetime


class PaperCandidateResponse(StrategyApiContract):
    id: UUID
    paper_run_id: UUID
    launch_event_id: int
    mint: str
    launch_observed_at: datetime
    observation_due_at: datetime
    created_at: datetime


class PaperDecisionResponse(StrategyApiContract):
    id: UUID
    paper_run_id: UUID
    paper_candidate_id: UUID
    strategy_version_id: UUID
    model_artifact_id: UUID
    paper_position_id: UUID | None
    quote_event_id: int | None
    decision_schema_version: str
    artifact_fingerprint: str
    strategy_fingerprint: str
    feature_catalog_version: str
    feature_schema_version: str
    feature_event_id_cutoff: int
    feature_event_ids: list[int]
    feature_values: dict[str, Any]
    model_inputs: dict[str, Any]
    missing_feature_keys: list[str]
    data_completeness: Decimal
    score: Decimal
    score_hex: str
    score_threshold: Decimal
    gate_results: list[dict[str, Any]]
    data_health: dict[str, Any]
    execution_quote: dict[str, Any] | None
    decision: str
    rejection_reasons: list[str]
    decision_hash: str
    decided_at: datetime
    created_at: datetime


class PaperRunEventListResponse(StrategyApiContract):
    items: list[PaperRunEventResponse]
    total: int


class PaperCandidateListResponse(StrategyApiContract):
    items: list[PaperCandidateResponse]
    total: int


class PaperDecisionListResponse(StrategyApiContract):
    items: list[PaperDecisionResponse]
    total: int
