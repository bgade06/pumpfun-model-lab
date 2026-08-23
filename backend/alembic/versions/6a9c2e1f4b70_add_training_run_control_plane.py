"""Add the durable training-run control plane.

Revision ID: 6a9c2e1f4b70
Revises: 31f6a2d4c8b9
Create Date: 2026-08-21
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "6a9c2e1f4b70"
down_revision: Union[str, Sequence[str], None] = "31f6a2d4c8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "training_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column("stage", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("progress", sa.Numeric(5, 4), server_default="0", nullable=False),
        sa.Column("normalized_spec", postgresql.JSONB(), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("spec_version", sa.String(length=32), nullable=False),
        sa.Column("feature_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("feature_schema_version", sa.String(length=32), nullable=False),
        sa.Column("data_cutoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dataset_summary", postgresql.JSONB(), nullable=True),
        sa.Column("error", postgresql.JSONB(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="training_runs_status",
        ),
        sa.CheckConstraint(
            "progress >= 0 AND progress <= 1",
            name="training_runs_progress",
        ),
        sa.CheckConstraint(
            "(status = 'queued' AND stage = 'queued') OR "
            "(status = 'running' AND stage IN "
            "('preparing_dataset', 'training', 'evaluating', 'persisting_artifact')) OR "
            "(status = 'succeeded' AND stage = 'complete') OR "
            "(status = 'failed' AND stage = 'failed') OR "
            "(status = 'cancelled' AND stage = 'cancelled')",
            name="training_runs_status_stage",
        ),
        sa.CheckConstraint(
            "status != 'failed' OR (error IS NOT NULL AND error != '{}'::jsonb)",
            name="training_runs_failed_error",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_runs"),
        sa.UniqueConstraint("client_request_id", name="uq_training_runs_client_request_id"),
    )
    op.create_index(
        "ix_training_runs_status_created_at",
        "training_runs",
        ["status", "created_at"],
        unique=False,
    )

    op.create_table(
        "training_run_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("training_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["training_run_id"],
            ["training_runs.id"],
            name="fk_training_run_events_training_run_id_training_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_run_events"),
    )
    op.create_index(
        "ix_training_run_events_run_created",
        "training_run_events",
        ["training_run_id", "created_at"],
        unique=False,
    )

    # Invariant: lifecycle fields may change, but the submitted request and data
    # cutoff remain immutable even if a future code path issues direct SQL.
    op.execute(
        """
        CREATE FUNCTION reject_training_run_identity_update()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.client_request_id IS DISTINCT FROM OLD.client_request_id
               OR NEW.name IS DISTINCT FROM OLD.name
               OR NEW.normalized_spec IS DISTINCT FROM OLD.normalized_spec
               OR NEW.spec_hash IS DISTINCT FROM OLD.spec_hash
               OR NEW.spec_version IS DISTINCT FROM OLD.spec_version
               OR NEW.feature_catalog_version IS DISTINCT FROM OLD.feature_catalog_version
               OR NEW.feature_schema_version IS DISTINCT FROM OLD.feature_schema_version
               OR NEW.data_cutoff_at IS DISTINCT FROM OLD.data_cutoff_at
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'training run identity and specification are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_runs_immutable_identity
        BEFORE UPDATE ON training_runs
        FOR EACH ROW EXECUTE FUNCTION reject_training_run_identity_update()
        """
    )
    # Invariant: direct SQL cannot skip the lifecycle graph or decrease progress.
    # Supported callers still use the repository so every accepted/rejected edge is audited.
    op.execute(
        """
        CREATE FUNCTION reject_invalid_training_run_lifecycle_update()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.progress < OLD.progress THEN
                RAISE EXCEPTION 'training run progress cannot decrease';
            END IF;
            IF NEW.status IS NOT DISTINCT FROM OLD.status
               AND NEW.stage IS NOT DISTINCT FROM OLD.stage THEN
                RETURN NEW;
            END IF;
            IF (OLD.status = 'queued' AND OLD.stage = 'queued'
                AND NEW.status = 'running' AND NEW.stage = 'preparing_dataset')
               OR (OLD.status = 'queued' AND OLD.stage = 'queued'
                   AND NEW.status = 'cancelled' AND NEW.stage = 'cancelled')
               OR (OLD.status = 'running'
                   AND NEW.status IN ('failed', 'cancelled')
                   AND NEW.stage = NEW.status)
               OR (OLD.status = 'running' AND OLD.stage = 'persisting_artifact'
                   AND NEW.status = 'succeeded' AND NEW.stage = 'complete')
               OR (OLD.status = 'running' AND NEW.status = 'running'
                   AND ((OLD.stage = 'preparing_dataset' AND NEW.stage = 'training')
                     OR (OLD.stage = 'training' AND NEW.stage = 'evaluating')
                     OR (OLD.stage = 'evaluating' AND NEW.stage = 'persisting_artifact'))) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'invalid training run lifecycle transition';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_runs_valid_lifecycle
        BEFORE UPDATE ON training_runs
        FOR EACH ROW EXECUTE FUNCTION reject_invalid_training_run_lifecycle_update()
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_training_run_event_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'training run audit events are append-only';
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_run_events_append_only
        BEFORE UPDATE OR DELETE ON training_run_events
        FOR EACH ROW EXECUTE FUNCTION reject_training_run_event_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_training_run_events_append_only ON training_run_events")
    op.execute("DROP FUNCTION reject_training_run_event_mutation()")
    op.execute("DROP TRIGGER trg_training_runs_valid_lifecycle ON training_runs")
    op.execute("DROP FUNCTION reject_invalid_training_run_lifecycle_update()")
    op.execute("DROP TRIGGER trg_training_runs_immutable_identity ON training_runs")
    op.execute("DROP FUNCTION reject_training_run_identity_update()")
    op.drop_index("ix_training_run_events_run_created", table_name="training_run_events")
    op.drop_table("training_run_events")
    op.drop_index("ix_training_runs_status_created_at", table_name="training_runs")
    op.drop_table("training_runs")
