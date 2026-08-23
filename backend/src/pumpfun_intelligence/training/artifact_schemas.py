"""Strict read contracts for finalized model artifacts and their evidence."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

ArtifactPartition = Literal["train", "validation", "test"]


class ArtifactContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ModelArtifactSummary(ArtifactContract):
    id: UUID
    training_run_id: UUID
    training_dataset_id: UUID
    artifact_schema_version: str
    model_family: str
    trainer_version: str
    scoring_version: str
    code_version: str
    selected_feature_keys: list[str]
    decision_threshold: float
    metrics_summary: dict[str, Any]
    artifact_fingerprint: str
    created_at: datetime
    finalized_at: datetime


class ModelArtifactDetail(ModelArtifactSummary):
    preprocessing_version: str
    evaluator_version: str
    serialization_format: str
    spec_hash: str
    dataset_fingerprint: str
    feature_catalog_version: str
    feature_schema_version: str
    model_payload: dict[str, Any]
    preprocessing: dict[str, Any]
    parameters: dict[str, Any]
    normalized_model_spec: dict[str, Any]
    training_metadata: dict[str, Any]
    runtime_manifest: dict[str, Any]
    prediction_set_fingerprint: str
    evaluation_set_fingerprint: str


class ModelArtifactListResponse(ArtifactContract):
    items: list[ModelArtifactSummary]
    total: int


class ArtifactEvaluationResponse(ArtifactContract):
    id: int
    model_artifact_id: UUID
    partition: ArtifactPartition
    evaluator_version: str
    sample_count: int
    positive_count: int
    negative_count: int
    metrics: dict[str, Any]
    undefined_metrics: dict[str, Any]
    prediction_set_fingerprint: str
    evaluation_fingerprint: str
    computed_at: datetime


class ArtifactEvaluationListResponse(ArtifactContract):
    items: list[ArtifactEvaluationResponse]
    total: int


class ModelPredictionResponse(ArtifactContract):
    id: int
    model_artifact_id: UUID
    training_dataset_id: UUID
    training_dataset_row_id: int
    mint: str
    launch_observed_at: datetime
    partition: ArtifactPartition
    fixed_label: bool
    score: float
    score_hex: str
    predicted_label: bool
    row_hash: str
    prediction_hash: str
    created_at: datetime


class ModelPredictionListResponse(ArtifactContract):
    items: list[ModelPredictionResponse]
    total: int
