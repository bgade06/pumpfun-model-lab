"""Read contracts for immutable training-dataset summaries."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class TrainingDatasetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    training_run_id: UUID
    dataset_schema_version: str
    builder_version: str
    partition_version: str
    spec_hash: str
    source_event_id_cutoff: int
    source_watermark_received_at: Optional[datetime]
    source_coverage_manifest: list[dict[str, Any]]
    data_cutoff_at: datetime
    training_start: datetime
    training_end: datetime
    observation_horizon_seconds: int
    label_horizon_seconds: int
    feature_catalog_version: str
    feature_schema_version: str
    selected_feature_keys: list[str]
    candidate_count: int
    included_count: int
    excluded_count: int
    positive_count: int
    negative_count: int
    train_count: int
    validation_count: int
    test_count: int
    exclusion_summary: dict[str, Any]
    partition_summary: dict[str, Any]
    baseline_summary: dict[str, Any]
    fingerprint: str
    built_at: datetime
    finalized_at: datetime
