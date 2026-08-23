"""Central ORM registry for application state and Alembic metadata."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.base import Base


class User(Base):
    """Authenticated human identity; API keys are stored separately."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Workspace(Base):
    """Tenant boundary for experiments, strategies, and paper deployments."""

    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WorkspaceMembership(Base):
    """Workspace role assigned to one active user."""

    __tablename__ = "workspace_memberships"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer')",
            name="workspace_memberships_role",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ApiKey(Base):
    """Revocable API credential; only its SHA-256 digest is persisted."""

    __tablename__ = "api_keys"
    __table_args__ = (Index("ix_api_keys_user_active", "user_id", "revoked_at"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuditEvent(Base):
    """Append-only actor audit across workspace-scoped HTTP mutations."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_workspace_created", "workspace_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        default=DEFAULT_WORKSPACE_ID,
    )
    actor_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    api_key_id: Mapped[Optional[UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
    )
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[Optional[str]] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ServiceHeartbeat(Base):
    """Mutable liveness record for independently deployed process roles."""

    __tablename__ = "service_heartbeats"
    __table_args__ = (
        CheckConstraint(
            "status IN ('healthy', 'degraded')",
            name="service_heartbeats_status",
        ),
        Index("ix_service_heartbeats_role_seen", "role", "last_seen_at"),
    )

    role: Mapped[str] = mapped_column(String(64), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Token(Base):
    __tablename__ = "tokens"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(Text)
    symbol: Mapped[Optional[str]] = mapped_column(Text)
    creator_wallet: Mapped[Optional[str]] = mapped_column(Text, index=True)
    metadata_uri: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    bonding_curve_address: Mapped[Optional[str]] = mapped_column(Text)
    initial_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    current_status: Mapped[str] = mapped_column(String(32), default="bonding", nullable=False)
    migrated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    migrated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    amm_pool: Mapped[Optional[str]] = mapped_column(Text)


class TokenEvent(Base):
    """Append-only normalized provider event used for causal reconstruction."""

    __tablename__ = "token_events"
    __table_args__ = (
        Index("ix_token_events_mint_time", "mint", "event_timestamp"),
        Index("ix_token_events_wallet_time", "wallet", "event_timestamp"),
        UniqueConstraint("event_fingerprint", name="uq_token_events_event_fingerprint"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mint: Mapped[Optional[str]] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    wallet: Mapped[Optional[str]] = mapped_column(Text)
    creator_wallet: Mapped[Optional[str]] = mapped_column(Text)
    token_name: Mapped[Optional[str]] = mapped_column(Text)
    token_symbol: Mapped[Optional[str]] = mapped_column(Text)
    metadata_uri: Mapped[Optional[str]] = mapped_column(Text)
    side: Mapped[Optional[str]] = mapped_column(String(8))
    token_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    sol_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    bonding_curve_progress: Mapped[Optional[Decimal]] = mapped_column(Numeric(9, 6))
    tx_signature: Mapped[Optional[str]] = mapped_column(Text, index=True)
    slot: Mapped[Optional[int]] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_fingerprint: Mapped[Optional[str]] = mapped_column(String(64))
    event_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TokenFeature(Base):
    """Point-in-time feature snapshot with explicit schema and row provenance."""

    __tablename__ = "token_features"
    __table_args__ = (
        UniqueConstraint(
            "mint",
            "feature_window_seconds",
            "feature_schema_version",
            "source_event_id_cutoff",
            name="uq_token_features_mint_window_schema_watermark",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mint: Mapped[str] = mapped_column(Text, index=True)
    feature_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    # Transitional name: this is the logical observation cutoff, not wall-clock compute time.
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    materialized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(Text, nullable=False)
    feature_row_version: Mapped[str] = mapped_column(Text, nullable=False)
    source_event_id_cutoff: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_event_count: Mapped[int] = mapped_column(Integer, nullable=False)
    graduation_probability: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    rug_probability: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    expected_return_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    final_alpha_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), index=True)


class Outcome(Base):
    """Mutable lifetime outcome; experiments freeze horizon-specific labels separately."""

    __tablename__ = "outcomes"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    graduated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    graduated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    peak_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    peak_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    rugged: Mapped[Optional[bool]] = mapped_column(Boolean)
    dev_sold_early: Mapped[Optional[bool]] = mapped_column(Boolean)
    max_drawdown: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    return_2x: Mapped[Optional[bool]] = mapped_column(Boolean)
    return_5x: Mapped[Optional[bool]] = mapped_column(Boolean)
    return_10x: Mapped[Optional[bool]] = mapped_column(Boolean)
    # Migration ingestion records the positive graduation target immediately,
    # then the outcome scheduler enriches the row from the full observed event
    # history. NULL therefore means "graduation known, rich labels pending."
    label_finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class IngestionCoverage(Base):
    """Persisted provider connection interval used to censor uncertain negatives."""

    __tablename__ = "ingestion_coverage"
    __table_args__ = (
        CheckConstraint(
            "last_heartbeat_at >= connected_at",
            name="ingestion_coverage_heartbeat_order",
        ),
        CheckConstraint(
            "disconnected_at IS NULL OR disconnected_at >= connected_at",
            name="ingestion_coverage_disconnect_order",
        ),
        CheckConstraint(
            "disconnected_at IS NULL OR disconnected_at <= last_heartbeat_at",
            name="ingestion_coverage_disconnect_heartbeat",
        ),
        Index(
            "ix_ingestion_coverage_source_stream_connected",
            "source",
            "stream",
            "connected_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    stream: Mapped[str] = mapped_column(String(64), nullable=False)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    disconnected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TrainingDataset(Base):
    """Immutable causal dataset snapshot owned by one training run."""

    __tablename__ = "training_datasets"
    __table_args__ = (
        CheckConstraint(
            "candidate_count = included_count + excluded_count",
            name="training_datasets_candidate_balance",
        ),
        CheckConstraint(
            "included_count = positive_count + negative_count",
            name="training_datasets_label_balance",
        ),
        CheckConstraint(
            "included_count = train_count + validation_count + test_count",
            name="training_datasets_partition_balance",
        ),
        CheckConstraint(
            "observation_horizon_seconds > 0 AND label_horizon_seconds > "
            "observation_horizon_seconds",
            name="training_datasets_horizon_order",
        ),
        CheckConstraint(
            "training_end > training_start",
            name="training_datasets_interval_order",
        ),
        CheckConstraint(
            "candidate_count >= 0 AND included_count >= 0 AND excluded_count >= 0 "
            "AND positive_count >= 0 AND negative_count >= 0 AND train_count >= 0 "
            "AND validation_count >= 0 AND test_count >= 0",
            name="training_datasets_counts_nonnegative",
        ),
        UniqueConstraint(
            "id",
            "training_run_id",
            name="uq_training_datasets_id_run",
        ),
        Index("ix_training_datasets_fingerprint", "fingerprint"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    training_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("training_runs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    dataset_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    builder_version: Mapped[str] = mapped_column(String(32), nullable=False)
    partition_version: Mapped[str] = mapped_column(String(32), nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_event_id_cutoff: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_watermark_received_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    source_coverage_manifest: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
    )
    data_cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    training_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    training_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observation_horizon_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    label_horizon_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    feature_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    selected_feature_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    included_count: Mapped[int] = mapped_column(Integer, nullable=False)
    excluded_count: Mapped[int] = mapped_column(Integer, nullable=False)
    positive_count: Mapped[int] = mapped_column(Integer, nullable=False)
    negative_count: Mapped[int] = mapped_column(Integer, nullable=False)
    train_count: Mapped[int] = mapped_column(Integer, nullable=False)
    validation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    test_count: Mapped[int] = mapped_column(Integer, nullable=False)
    exclusion_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    partition_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    baseline_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    built_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class TrainingDatasetRow(Base):
    """Immutable included or excluded candidate in a dataset snapshot."""

    __tablename__ = "training_dataset_rows"
    __table_args__ = (
        UniqueConstraint(
            "training_dataset_id",
            "mint",
            name="uq_training_dataset_rows_dataset_mint",
        ),
        UniqueConstraint(
            "id",
            "training_dataset_id",
            name="uq_training_dataset_rows_id_dataset",
        ),
        CheckConstraint(
            "disposition IN ('included', 'excluded')",
            name="training_dataset_rows_disposition",
        ),
        CheckConstraint(
            "partition IS NULL OR partition IN ('train', 'validation', 'test')",
            name="training_dataset_rows_partition",
        ),
        CheckConstraint(
            "(disposition = 'included' AND partition IS NOT NULL AND fixed_label IS NOT NULL) "
            "OR (disposition = 'excluded' AND partition IS NULL)",
            name="training_dataset_rows_shape",
        ),
        CheckConstraint(
            "(disposition = 'included' AND jsonb_array_length(exclusion_codes) = 0) "
            "OR (disposition = 'excluded' AND jsonb_array_length(exclusion_codes) > 0)",
            name="training_dataset_rows_exclusion_shape",
        ),
        CheckConstraint(
            "data_completeness >= 0 AND data_completeness <= 1",
            name="training_dataset_rows_completeness",
        ),
        CheckConstraint(
            "observation_at > launch_observed_at AND label_cutoff_at > observation_at",
            name="training_dataset_rows_cutoff_order",
        ),
        Index(
            "ix_training_dataset_rows_dataset_partition",
            "training_dataset_id",
            "partition",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    training_dataset_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("training_datasets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    mint: Mapped[str] = mapped_column(Text, nullable=False)
    launch_event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
        nullable=False,
    )
    migration_event_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
    )
    provider_launched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    launch_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observation_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    label_cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    migrated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    migration_received_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    feature_values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    missing_feature_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    feature_event_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    data_completeness: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    fixed_label: Mapped[Optional[bool]] = mapped_column(Boolean)
    label_source: Mapped[Optional[str]] = mapped_column(String(32))
    disposition: Mapped[str] = mapped_column(String(16), nullable=False)
    partition: Mapped[Optional[str]] = mapped_column(String(16))
    exclusion_codes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    exclusion_details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ModelArtifact(Base):
    """Finalized, portable model produced by one immutable training run."""

    __tablename__ = "model_artifacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["training_dataset_id", "training_run_id"],
            ["training_datasets.id", "training_datasets.training_run_id"],
            name="fk_model_artifacts_dataset_run",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("training_run_id", name="uq_model_artifacts_training_run_id"),
        UniqueConstraint(
            "training_dataset_id",
            name="uq_model_artifacts_training_dataset_id",
        ),
        UniqueConstraint(
            "id",
            "training_dataset_id",
            name="uq_model_artifacts_id_dataset",
        ),
        CheckConstraint(
            "decision_threshold > 0 AND decision_threshold < 1",
            name="model_artifacts_decision_threshold",
        ),
        Index("ix_model_artifacts_fingerprint", "artifact_fingerprint"),
        Index("ix_model_artifacts_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    training_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    training_dataset_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    artifact_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_family: Mapped[str] = mapped_column(String(32), nullable=False)
    trainer_version: Mapped[str] = mapped_column(String(64), nullable=False)
    preprocessing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluator_version: Mapped[str] = mapped_column(String(64), nullable=False)
    scoring_version: Mapped[str] = mapped_column(String(64), nullable=False)
    serialization_format: Mapped[str] = mapped_column(String(32), nullable=False)
    code_version: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    feature_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    selected_feature_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    model_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preprocessing: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    normalized_model_spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    training_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    runtime_manifest: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    decision_threshold: Mapped[Decimal] = mapped_column(Numeric(12, 10), nullable=False)
    prediction_set_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluation_set_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    metrics_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    artifact_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ModelPrediction(Base):
    """Append-only score for one included row under one model artifact."""

    __tablename__ = "model_predictions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["model_artifact_id", "training_dataset_id"],
            ["model_artifacts.id", "model_artifacts.training_dataset_id"],
            name="fk_model_predictions_artifact_dataset",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["training_dataset_row_id", "training_dataset_id"],
            ["training_dataset_rows.id", "training_dataset_rows.training_dataset_id"],
            name="fk_model_predictions_row_dataset",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "model_artifact_id",
            "training_dataset_row_id",
            name="uq_model_predictions_artifact_row",
        ),
        CheckConstraint(
            "partition IN ('train', 'validation', 'test')",
            name="model_predictions_partition",
        ),
        CheckConstraint(
            "score >= 0 AND score <= 1",
            name="model_predictions_score",
        ),
        Index(
            "ix_model_predictions_artifact_partition_score",
            "model_artifact_id",
            "partition",
            "score",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_artifact_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    training_dataset_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    training_dataset_row_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    partition: Mapped[str] = mapped_column(String(16), nullable=False)
    fixed_label: Mapped[bool] = mapped_column(Boolean, nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(20, 18), nullable=False)
    score_hex: Mapped[str] = mapped_column(String(32), nullable=False)
    predicted_label: Mapped[bool] = mapped_column(Boolean, nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prediction_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ArtifactEvaluation(Base):
    """Append-only metrics for one artifact partition."""

    __tablename__ = "artifact_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "model_artifact_id",
            "partition",
            name="uq_artifact_evaluations_artifact_partition",
        ),
        CheckConstraint(
            "partition IN ('train', 'validation', 'test')",
            name="artifact_evaluations_partition",
        ),
        CheckConstraint(
            "sample_count = positive_count + negative_count",
            name="artifact_evaluations_label_balance",
        ),
        CheckConstraint(
            "sample_count >= 0 AND positive_count >= 0 AND negative_count >= 0",
            name="artifact_evaluations_counts_nonnegative",
        ),
        Index(
            "ix_artifact_evaluations_artifact_partition",
            "model_artifact_id",
            "partition",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_artifact_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    partition: Mapped[str] = mapped_column(String(16), nullable=False)
    evaluator_version: Mapped[str] = mapped_column(String(64), nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    positive_count: Mapped[int] = mapped_column(Integer, nullable=False)
    negative_count: Mapped[int] = mapped_column(Integer, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    undefined_metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prediction_set_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluation_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ModelEvaluation(Base):
    """Legacy global evaluation; model artifacts replace it in Step 4."""

    __tablename__ = "model_evaluations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    model_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    train_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    test_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    positive_labels: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    test_base_rate: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    test_auc: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    top_bucket_lift: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class TrainingRun(Base):
    """Durable, immutable request to build and evaluate one model artifact."""

    __tablename__ = "training_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="training_runs_status",
        ),
        CheckConstraint(
            "progress >= 0 AND progress <= 1",
            name="training_runs_progress",
        ),
        CheckConstraint(
            "(status = 'queued' AND stage = 'queued') OR "
            "(status = 'running' AND stage IN "
            "('preparing_dataset', 'training', 'evaluating', 'persisting_artifact')) OR "
            "(status = 'succeeded' AND stage = 'complete') OR "
            "(status = 'failed' AND stage = 'failed') OR "
            "(status = 'cancelled' AND stage = 'cancelled')",
            name="training_runs_status_stage",
        ),
        CheckConstraint(
            "status != 'failed' OR (error IS NOT NULL AND error != '{}'::jsonb)",
            name="training_runs_failed_error",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="training_runs_attempt_count_nonnegative",
        ),
        CheckConstraint(
            "completion_contract_version IN ('legacy_no_artifact_v0', 'model_artifact_v1')",
            name="training_runs_completion_contract_version",
        ),
        CheckConstraint(
            "(worker_id IS NULL AND lease_expires_at IS NULL AND heartbeat_at IS NULL) OR "
            "(worker_id IS NOT NULL AND lease_expires_at IS NOT NULL "
            "AND heartbeat_at IS NOT NULL AND lease_expires_at > heartbeat_at)",
            name="training_runs_lease_shape",
        ),
        CheckConstraint(
            "status NOT IN ('queued', 'succeeded', 'failed', 'cancelled') OR worker_id IS NULL",
            name="training_runs_terminal_has_no_lease",
        ),
        Index("ix_training_runs_status_created_at", "status", "created_at"),
        Index(
            "ix_training_runs_claimable",
            "status",
            "next_attempt_at",
            "lease_expires_at",
            "created_at",
        ),
        UniqueConstraint(
            "workspace_id",
            "client_request_id",
            name="uq_training_runs_workspace_request",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        default=DEFAULT_WORKSPACE_ID,
    )
    client_request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    progress: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("0"))

    # The resolved contract and cutoff define the immutable identity of this run.
    normalized_spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_event_id_cutoff: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_watermark_received_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    source_coverage_manifest: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
    )

    dataset_summary: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    error: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    completion_contract_version: Mapped[str] = mapped_column(
        String(32), server_default="model_artifact_v1", nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    worker_id: Mapped[Optional[str]] = mapped_column(String(128))
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class TrainingRunEvent(Base):
    """Append-only audit record for accepted and rejected lifecycle transitions."""

    __tablename__ = "training_run_events"
    __table_args__ = (Index("ix_training_run_events_run_created", "training_run_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    training_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("training_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[Optional[str]] = mapped_column(String(500))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Strategy(Base):
    """Stable user-facing strategy identity; revisions live in strategy_versions."""

    __tablename__ = "strategies"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_strategies_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "client_request_id",
            name="uq_strategies_workspace_request",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        default=DEFAULT_WORKSPACE_ID,
    )
    client_request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StrategyVersion(Base):
    """Immutable strategy contract pinned to one finalized model artifact."""

    __tablename__ = "strategy_versions"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id",
            "version",
            name="uq_strategy_versions_strategy_version",
        ),
        UniqueConstraint(
            "id",
            "strategy_id",
            "model_artifact_id",
            "workspace_id",
            name="uq_strategy_versions_id_strategy_artifact",
        ),
        UniqueConstraint(
            "workspace_id",
            "client_request_id",
            name="uq_strategy_versions_workspace_request",
        ),
        ForeignKeyConstraint(
            ["strategy_id", "workspace_id"],
            ["strategies.id", "strategies.workspace_id"],
            name="fk_strategy_versions_strategy_workspace",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version > 0", name="strategy_versions_version_positive"),
        Index("ix_strategy_versions_fingerprint", "version_fingerprint"),
        Index("ix_strategy_versions_strategy_created", "strategy_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    strategy_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        default=DEFAULT_WORKSPACE_ID,
    )
    client_request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    model_artifact_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    strategy_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    normalized_spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperRun(Base):
    """Forward-only deployment pinned to one immutable strategy version."""

    __tablename__ = "paper_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["strategy_version_id", "strategy_id", "model_artifact_id", "workspace_id"],
            [
                "strategy_versions.id",
                "strategy_versions.strategy_id",
                "strategy_versions.model_artifact_id",
                "strategy_versions.workspace_id",
            ],
            name="fk_paper_runs_strategy_version_identity",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "id",
            "strategy_version_id",
            name="uq_paper_runs_id_strategy_version",
        ),
        UniqueConstraint(
            "workspace_id",
            "client_request_id",
            name="uq_paper_runs_workspace_request",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'paused', 'stopping', 'stopped')",
            name="paper_runs_status",
        ),
        CheckConstraint(
            "(status = 'draft' AND activation_event_id_cutoff IS NULL "
            "AND activated_at IS NULL) OR "
            "(status != 'draft' AND activation_event_id_cutoff IS NOT NULL "
            "AND activated_at IS NOT NULL)",
            name="paper_runs_activation_shape",
        ),
        CheckConstraint(
            "paused_at IS NULL OR paused_at >= activated_at",
            name="paper_runs_pause_order",
        ),
        CheckConstraint(
            "(status = 'stopped' AND stopped_at IS NOT NULL "
            "AND stopped_at >= activated_at) OR "
            "(status != 'stopped' AND stopped_at IS NULL)",
            name="paper_runs_stop_shape",
        ),
        CheckConstraint(
            "(worker_id IS NULL AND lease_expires_at IS NULL AND heartbeat_at IS NULL) OR "
            "(worker_id IS NOT NULL AND lease_expires_at IS NOT NULL "
            "AND heartbeat_at IS NOT NULL)",
            name="paper_runs_lease_shape",
        ),
        CheckConstraint(
            "lease_generation >= 0",
            name="paper_runs_lease_generation_nonnegative",
        ),
        Index("ix_paper_runs_strategy_created", "strategy_id", "created_at"),
        Index(
            "ix_paper_runs_claim",
            "status",
            "lease_expires_at",
            "last_processed_at",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        default=DEFAULT_WORKSPACE_ID,
    )
    client_request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    model_artifact_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    run_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    activation_event_id_cutoff: Mapped[Optional[int]] = mapped_column(BigInteger)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[Optional[str]] = mapped_column(String(128))
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    lease_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PaperRunEvent(Base):
    """Append-only audit evidence for accepted and rejected run commands."""

    __tablename__ = "paper_run_events"
    __table_args__ = (Index("ix_paper_run_events_run_created", "paper_run_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paper_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("paper_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[Optional[str]] = mapped_column(String(500))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperCandidate(Base):
    """Immutable post-activation launch assigned to one paper deployment."""

    __tablename__ = "paper_candidates"
    __table_args__ = (
        UniqueConstraint(
            "paper_run_id",
            "launch_event_id",
            name="uq_paper_candidates_run_launch",
        ),
        UniqueConstraint("paper_run_id", "mint", name="uq_paper_candidates_run_mint"),
        UniqueConstraint("id", "paper_run_id", name="uq_paper_candidates_id_run"),
        CheckConstraint(
            "observation_due_at > launch_observed_at",
            name="paper_candidates_observation_order",
        ),
        Index("ix_paper_candidates_run_due", "paper_run_id", "observation_due_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("paper_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    launch_event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
        nullable=False,
    )
    mint: Mapped[str] = mapped_column(Text, nullable=False)
    launch_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observation_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperAccount(Base):
    """Immutable cash account configuration owned by one paper run."""

    __tablename__ = "paper_accounts"
    __table_args__ = (
        UniqueConstraint("paper_run_id", name="uq_paper_accounts_paper_run_id"),
        UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_accounts_id_run",
        ),
        CheckConstraint("base_currency = 'SOL'", name="paper_accounts_base_currency"),
        CheckConstraint(
            "initial_cash_sol > 0",
            name="paper_accounts_initial_cash_positive",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("paper_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    base_currency: Mapped[str] = mapped_column(String(8), nullable=False, default="SOL")
    initial_cash_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperPosition(Base):
    """Run-scoped position projection anchored to its opening strategy version."""

    __tablename__ = "paper_positions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_run_id", "strategy_version_id"],
            ["paper_runs.id", "paper_runs.strategy_version_id"],
            name="fk_paper_positions_run_strategy_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "id",
            "paper_run_id",
            "strategy_version_id",
            name="uq_paper_positions_id_run_strategy",
        ),
        CheckConstraint(
            "status IN ('open', 'closed')",
            name="paper_positions_status",
        ),
        CheckConstraint(
            "initial_quantity > 0 AND remaining_quantity >= 0 "
            "AND remaining_quantity <= initial_quantity",
            name="paper_positions_quantity_bounds",
        ),
        CheckConstraint(
            "total_cost_basis_sol > 0",
            name="paper_positions_cost_basis_positive",
        ),
        CheckConstraint(
            "peak_price_sol_per_token > 0",
            name="paper_positions_peak_price_positive",
        ),
        CheckConstraint(
            "completed_take_profit_steps >= 0",
            name="paper_positions_take_profit_steps_nonnegative",
        ),
        CheckConstraint(
            "trailing_armed_at IS NULL OR trailing_armed_at >= opened_at",
            name="paper_positions_trailing_arm_order",
        ),
        CheckConstraint(
            "last_quote_observed_at <= updated_at",
            name="paper_positions_quote_cutoff_order",
        ),
        CheckConstraint(
            "(status = 'open' AND remaining_quantity > 0 AND closed_at IS NULL) OR "
            "(status = 'closed' AND remaining_quantity = 0 AND closed_at IS NOT NULL "
            "AND closed_at >= opened_at)",
            name="paper_positions_lifecycle_shape",
        ),
        Index("ix_paper_positions_run_status", "paper_run_id", "status"),
        Index(
            "uq_paper_positions_open_run_mint",
            "paper_run_id",
            "mint",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    mint: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_quote_observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_source_event_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
    )
    initial_quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    total_cost_basis_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    realized_pnl_sol: Mapped[Decimal] = mapped_column(
        Numeric(38, 18), nullable=False, default=Decimal("0")
    )
    peak_price_sol_per_token: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    trailing_armed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_take_profit_steps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PaperDecision(Base):
    """Append-only reconstruction record for one candidate evaluation."""

    __tablename__ = "paper_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_candidate_id", "paper_run_id"],
            ["paper_candidates.id", "paper_candidates.paper_run_id"],
            name="fk_paper_decisions_candidate_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["paper_run_id", "strategy_version_id"],
            ["paper_runs.id", "paper_runs.strategy_version_id"],
            name="fk_paper_decisions_run_strategy",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_decisions_position_run_strategy",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("paper_candidate_id", name="uq_paper_decisions_candidate"),
        CheckConstraint(
            "decision IN ('entered', 'rejected')",
            name="paper_decisions_decision",
        ),
        CheckConstraint(
            "score >= 0 AND score <= 1 AND score_threshold > 0 AND score_threshold < 1",
            name="paper_decisions_score_bounds",
        ),
        CheckConstraint(
            "data_completeness >= 0 AND data_completeness <= 1",
            name="paper_decisions_completeness",
        ),
        CheckConstraint(
            "feature_event_id_cutoff >= 0",
            name="paper_decisions_feature_cutoff",
        ),
        CheckConstraint(
            "(decision = 'entered' AND paper_position_id IS NOT NULL "
            "AND jsonb_array_length(rejection_reasons) = 0) OR "
            "(decision = 'rejected' AND paper_position_id IS NULL "
            "AND jsonb_array_length(rejection_reasons) > 0)",
            name="paper_decisions_outcome_shape",
        ),
        Index("ix_paper_decisions_run_decided", "paper_run_id", "decided_at"),
        Index("ix_paper_decisions_run_score", "paper_run_id", "score"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_candidate_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    model_artifact_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    paper_position_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True))
    quote_event_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
    )
    decision_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    artifact_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    feature_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_event_id_cutoff: Mapped[int] = mapped_column(BigInteger, nullable=False)
    feature_event_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    feature_values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    model_inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    missing_feature_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    data_completeness: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(20, 18), nullable=False)
    score_hex: Mapped[str] = mapped_column(String(32), nullable=False)
    score_threshold: Mapped[Decimal] = mapped_column(Numeric(20, 18), nullable=False)
    gate_results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    data_health: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    execution_quote: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    rejection_reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    decision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperOrder(Base):
    """Immutable market-order intent persisted before its simulated fills."""

    __tablename__ = "paper_orders"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_orders_position_run_strategy",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "paper_run_id",
            "client_order_id",
            name="uq_paper_orders_run_client_order",
        ),
        UniqueConstraint(
            "id",
            "paper_run_id",
            "paper_position_id",
            "strategy_version_id",
            "side",
            name="uq_paper_orders_fill_identity",
        ),
        CheckConstraint("side IN ('buy', 'sell')", name="paper_orders_side"),
        CheckConstraint("order_type = 'market'", name="paper_orders_type"),
        CheckConstraint(
            "reason IN ('entry', 'hard_stop', 'trailing_stop', 'max_hold', 'manual') "
            "OR reason ~ '^take_profit_[1-8]$'",
            name="paper_orders_reason",
        ),
        CheckConstraint(
            "(side = 'buy' AND requested_notional_sol > 0 "
            "AND requested_quantity IS NULL) OR "
            "(side = 'sell' AND requested_quantity > 0 "
            "AND requested_notional_sol IS NULL)",
            name="paper_orders_request_shape",
        ),
        Index("ix_paper_orders_run_submitted", "paper_run_id", "submitted_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_position_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    client_order_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False, default="market")
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_notional_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    requested_quantity: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaperFill(Base):
    """Append-only simulated execution with explicit reference and execution prices."""

    __tablename__ = "paper_fills"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_fills_account_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "paper_order_id",
                "paper_run_id",
                "paper_position_id",
                "strategy_version_id",
                "side",
            ],
            [
                "paper_orders.id",
                "paper_orders.paper_run_id",
                "paper_orders.paper_position_id",
                "paper_orders.strategy_version_id",
                "paper_orders.side",
            ],
            name="fk_paper_fills_order_identity",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_fills_id_run",
        ),
        UniqueConstraint(
            "paper_order_id",
            "fill_sequence",
            name="uq_paper_fills_order_sequence",
        ),
        CheckConstraint("side IN ('buy', 'sell')", name="paper_fills_side"),
        CheckConstraint("fill_sequence > 0", name="paper_fills_sequence_positive"),
        CheckConstraint(
            "reference_price_sol_per_token > 0 AND execution_price_sol_per_token > 0",
            name="paper_fills_prices_positive",
        ),
        CheckConstraint(
            "(side = 'buy' AND execution_price_sol_per_token >= "
            "reference_price_sol_per_token) OR "
            "(side = 'sell' AND execution_price_sol_per_token <= "
            "reference_price_sol_per_token)",
            name="paper_fills_adverse_execution",
        ),
        CheckConstraint(
            "quantity > 0 AND gross_notional_sol > 0",
            name="paper_fills_amounts_positive",
        ),
        CheckConstraint(
            "occurred_at >= quote_observed_at",
            name="paper_fills_quote_time_order",
        ),
        Index("ix_paper_fills_run_occurred", "paper_run_id", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_account_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_order_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_position_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    fill_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    source_event_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("token_events.id", ondelete="RESTRICT"),
    )
    reference_price_sol_per_token: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    execution_price_sol_per_token: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    gross_notional_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    quote_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaperFillCost(Base):
    """Append-only per-fill cost; slippage is recorded as embedded execution cost."""

    __tablename__ = "paper_fill_costs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_fill_id", "paper_run_id"],
            ["paper_fills.id", "paper_fills.paper_run_id"],
            name="fk_paper_fill_costs_fill_run",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "paper_fill_id",
            "cost_type",
            name="uq_paper_fill_costs_fill_type",
        ),
        CheckConstraint(
            "cost_type IN ('trading_fee', 'slippage', 'priority_fee')",
            name="paper_fill_costs_type",
        ),
        CheckConstraint("amount_sol >= 0", name="paper_fill_costs_amount_nonnegative"),
        CheckConstraint(
            "is_embedded = (cost_type = 'slippage')",
            name="paper_fill_costs_embedded_shape",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_fill_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    cost_type: Mapped[str] = mapped_column(String(24), nullable=False)
    amount_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    is_embedded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    calculation_basis: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperCashLedgerEntry(Base):
    """Append-only signed cash movement; balances are sums, never mutable columns."""

    __tablename__ = "paper_cash_ledger_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_cash_ledger_entries_account_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["paper_fill_id", "paper_run_id"],
            ["paper_fills.id", "paper_fills.paper_run_id"],
            name="fk_paper_cash_ledger_entries_fill_run",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "paper_account_id",
            "entry_key",
            name="uq_paper_cash_ledger_entries_account_key",
        ),
        CheckConstraint(
            "entry_type IN ('initial_deposit', 'trade', 'trading_fee', 'priority_fee')",
            name="paper_cash_ledger_entries_type",
        ),
        CheckConstraint("amount_sol != 0", name="paper_cash_ledger_entries_amount_nonzero"),
        CheckConstraint(
            "(entry_type = 'initial_deposit' AND paper_fill_id IS NULL "
            "AND amount_sol > 0) OR "
            "(entry_type = 'trade' AND paper_fill_id IS NOT NULL) OR "
            "(entry_type IN ('trading_fee', 'priority_fee') "
            "AND paper_fill_id IS NOT NULL AND amount_sol < 0)",
            name="paper_cash_ledger_entries_shape",
        ),
        Index(
            "ix_paper_cash_ledger_entries_account_occurred",
            "paper_account_id",
            "occurred_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_account_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_fill_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True))
    entry_key: Mapped[str] = mapped_column(String(128), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)
    amount_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperEquitySnapshot(Base):
    """Append-only account valuation used to reconcile cash, exposure, and PnL."""

    __tablename__ = "paper_equity_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_equity_snapshots_account_run",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_equity_snapshots_id_run",
        ),
        UniqueConstraint(
            "paper_run_id",
            "sequence",
            name="uq_paper_equity_snapshots_run_sequence",
        ),
        CheckConstraint("sequence > 0", name="paper_equity_snapshots_sequence_positive"),
        CheckConstraint(
            "source_event_id_cutoff >= 0",
            name="paper_equity_snapshots_cutoff_nonnegative",
        ),
        CheckConstraint(
            "gross_exposure_sol >= 0 AND cumulative_costs_sol >= 0 AND open_position_count >= 0",
            name="paper_equity_snapshots_values_nonnegative",
        ),
        CheckConstraint(
            "equity_sol = cash_balance_sol + gross_exposure_sol",
            name="paper_equity_snapshots_equity_balance",
        ),
        Index("ix_paper_equity_snapshots_run_observed", "paper_run_id", "observed_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_account_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    source_event_id_cutoff: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cash_balance_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    gross_exposure_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    equity_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    realized_pnl_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    unrealized_pnl_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    cumulative_costs_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    open_position_count: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperPositionExposureSnapshot(Base):
    """Append-only position-level mark supporting each equity snapshot."""

    __tablename__ = "paper_position_exposure_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["paper_equity_snapshot_id", "paper_run_id"],
            ["paper_equity_snapshots.id", "paper_equity_snapshots.paper_run_id"],
            name="fk_paper_position_exposure_snapshot_equity_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_position_exposure_snapshot_position_run_strategy",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "paper_equity_snapshot_id",
            "paper_position_id",
            name="uq_paper_position_exposure_snapshot_equity_position",
        ),
        CheckConstraint(
            "mark_price_sol_per_token > 0 AND remaining_quantity > 0 "
            "AND market_value_sol > 0 AND remaining_cost_basis_sol >= 0",
            name="paper_position_exposure_snapshot_values",
        ),
        CheckConstraint(
            "unrealized_pnl_sol = market_value_sol - remaining_cost_basis_sol",
            name="paper_position_exposure_snapshot_pnl_balance",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paper_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_equity_snapshot_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    paper_position_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    strategy_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    mark_price_sol_per_token: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    market_value_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    remaining_cost_basis_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    unrealized_pnl_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)


class PaperTrade(Base):
    """Legacy global position retained read-only until Step 7 runtime/UI parity.

    No real money — mirrors the execution path so strategy expectancy can be
    measured before any live trading. It is never backfilled from the new ledger.
    """

    __tablename__ = "paper_trades"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    entry_alpha_score: Mapped[int] = mapped_column(Integer, nullable=False)
    position_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)
    fraction_sold: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=0, nullable=False)
    realized_pnl_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    realized_multiple: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    max_unrealized_multiple: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    max_drawdown: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    exits: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    reasons: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class WalletLineage(Base):
    """Who funded a wallet — one resolved edge of the funding graph.

    status: resolved (funded_by set) | cex (parent is a known exchange) |
    deep (history too long to walk cheaply; infra/CEX-like) | unresolved
    (no history found) | error. Terminal states are stored so a wallet is
    never re-fetched.
    """

    __tablename__ = "wallet_lineage"

    wallet: Mapped[str] = mapped_column(Text, primary_key=True)
    funded_by: Mapped[Optional[str]] = mapped_column(Text, index=True)
    funded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    tx_signature: Mapped[Optional[str]] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
