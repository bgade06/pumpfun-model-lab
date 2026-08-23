"""Versioned operational status contracts."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class OperationsContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ServiceHeartbeatResponse(OperationsContract):
    role: str
    instance_id: str
    status: str
    started_at: datetime
    last_seen_at: datetime
    stale: bool
    details: dict[str, Any]


class CrossProviderAnomalyResponse(OperationsContract):
    tx_signature: str
    mint: str | None
    event_type: str
    provider_count: int
    fingerprint_count: int
    sources: list[str]


class OperationsStatusResponse(OperationsContract):
    schema_version: str = "operations_status_v1"
    healthy: bool
    generated_at: datetime
    heartbeats: list[ServiceHeartbeatResponse]
    cross_provider_anomalies: list[CrossProviderAnomalyResponse]
