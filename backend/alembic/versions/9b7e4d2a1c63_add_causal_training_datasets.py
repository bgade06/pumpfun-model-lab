"""Add frozen event watermarks and immutable causal datasets.

Revision ID: 9b7e4d2a1c63
Revises: 6a9c2e1f4b70
Create Date: 2026-08-21
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "9b7e4d2a1c63"
down_revision: Union[str, Sequence[str], None] = "6a9c2e1f4b70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("token_events", sa.Column("creator_wallet", sa.Text(), nullable=True))
    op.add_column("token_events", sa.Column("token_name", sa.Text(), nullable=True))
    op.add_column("token_events", sa.Column("token_symbol", sa.Text(), nullable=True))
    op.add_column("token_events", sa.Column("metadata_uri", sa.Text(), nullable=True))
    op.add_column(
        "token_events",
        sa.Column("event_fingerprint", sa.String(length=64), nullable=True),
    )
    op.execute(
        """
        UPDATE token_events
        SET creator_wallet = COALESCE(raw_payload->>'traderPublicKey', raw_payload->>'wallet'),
            token_name = raw_payload->>'name',
            token_symbol = raw_payload->>'symbol',
            metadata_uri = COALESCE(raw_payload->>'uri', raw_payload->>'metadataUri')
        WHERE event_type = 'new_token'
        """
    )
    op.create_unique_constraint(
        "uq_token_events_event_fingerprint",
        "token_events",
        ["event_fingerprint"],
    )

    op.add_column(
        "token_features",
        sa.Column(
            "source_event_id_cutoff",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "token_features",
        sa.Column(
            "source_event_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.drop_constraint(
        "uq_token_features_mint_window_schema",
        "token_features",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_token_features_mint_window_schema_watermark",
        "token_features",
        [
            "mint",
            "feature_window_seconds",
            "feature_schema_version",
            "source_event_id_cutoff",
        ],
    )
    op.alter_column(
        "token_features",
        "source_event_id_cutoff",
        existing_type=sa.BigInteger(),
        server_default=None,
    )
    op.alter_column(
        "token_features",
        "source_event_count",
        existing_type=sa.Integer(),
        server_default=None,
    )

    op.add_column(
        "training_runs",
        sa.Column("source_event_id_cutoff", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "training_runs",
        sa.Column(
            "source_watermark_received_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "training_runs",
        sa.Column("source_coverage_manifest", postgresql.JSONB(), nullable=True),
    )
    # Existing runs receive the best available migration-time snapshot.
    op.execute(
        """
        UPDATE training_runs AS run
        SET source_event_id_cutoff = COALESCE((
                SELECT MAX(event.id)
                FROM token_events AS event
                WHERE event.received_at <= run.data_cutoff_at
            ), 0),
            source_watermark_received_at = (
                SELECT MAX(event.received_at)
                FROM token_events AS event
                WHERE event.received_at <= run.data_cutoff_at
            )
        """
    )
    op.alter_column(
        "training_runs",
        "source_event_id_cutoff",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.execute("UPDATE training_runs SET source_coverage_manifest = '[]'::jsonb")
    op.alter_column(
        "training_runs",
        "source_coverage_manifest",
        existing_type=postgresql.JSONB(),
        nullable=False,
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_training_run_identity_update()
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
               OR NEW.source_event_id_cutoff IS DISTINCT FROM OLD.source_event_id_cutoff
               OR NEW.source_watermark_received_at
                  IS DISTINCT FROM OLD.source_watermark_received_at
               OR NEW.source_coverage_manifest IS DISTINCT FROM OLD.source_coverage_manifest
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'training run identity and specification are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )

    op.create_table(
        "ingestion_coverage",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("stream", sa.String(length=64), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "last_heartbeat_at >= connected_at",
            name="ingestion_coverage_heartbeat_order",
        ),
        sa.CheckConstraint(
            "disconnected_at IS NULL OR disconnected_at >= connected_at",
            name="ingestion_coverage_disconnect_order",
        ),
        sa.CheckConstraint(
            "disconnected_at IS NULL OR disconnected_at <= last_heartbeat_at",
            name="ingestion_coverage_disconnect_heartbeat",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_coverage"),
    )
    op.create_index(
        "ix_ingestion_coverage_source_stream_connected",
        "ingestion_coverage",
        ["source", "stream", "connected_at"],
        unique=False,
    )

    op.create_table(
        "training_datasets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("training_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_schema_version", sa.String(length=32), nullable=False),
        sa.Column("builder_version", sa.String(length=32), nullable=False),
        sa.Column("partition_version", sa.String(length=32), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("source_event_id_cutoff", sa.BigInteger(), nullable=False),
        sa.Column(
            "source_watermark_received_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column("source_coverage_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("data_cutoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("training_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("training_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation_horizon_seconds", sa.Integer(), nullable=False),
        sa.Column("label_horizon_seconds", sa.Integer(), nullable=False),
        sa.Column("feature_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("feature_schema_version", sa.String(length=32), nullable=False),
        sa.Column("selected_feature_keys", postgresql.JSONB(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("included_count", sa.Integer(), nullable=False),
        sa.Column("excluded_count", sa.Integer(), nullable=False),
        sa.Column("positive_count", sa.Integer(), nullable=False),
        sa.Column("negative_count", sa.Integer(), nullable=False),
        sa.Column("train_count", sa.Integer(), nullable=False),
        sa.Column("validation_count", sa.Integer(), nullable=False),
        sa.Column("test_count", sa.Integer(), nullable=False),
        sa.Column("exclusion_summary", postgresql.JSONB(), nullable=False),
        sa.Column("partition_summary", postgresql.JSONB(), nullable=False),
        sa.Column("baseline_summary", postgresql.JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "built_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "candidate_count = included_count + excluded_count",
            name="training_datasets_candidate_balance",
        ),
        sa.CheckConstraint(
            "included_count = positive_count + negative_count",
            name="training_datasets_label_balance",
        ),
        sa.CheckConstraint(
            "included_count = train_count + validation_count + test_count",
            name="training_datasets_partition_balance",
        ),
        sa.CheckConstraint(
            "observation_horizon_seconds > 0 AND label_horizon_seconds > "
            "observation_horizon_seconds",
            name="training_datasets_horizon_order",
        ),
        sa.CheckConstraint(
            "training_end > training_start",
            name="training_datasets_interval_order",
        ),
        sa.CheckConstraint(
            "candidate_count >= 0 AND included_count >= 0 AND excluded_count >= 0 "
            "AND positive_count >= 0 AND negative_count >= 0 AND train_count >= 0 "
            "AND validation_count >= 0 AND test_count >= 0",
            name="training_datasets_counts_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["training_run_id"],
            ["training_runs.id"],
            name="fk_training_datasets_training_run_id_training_runs",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_datasets"),
        sa.UniqueConstraint(
            "training_run_id",
            name="uq_training_datasets_training_run_id",
        ),
    )
    op.create_index(
        "ix_training_datasets_fingerprint",
        "training_datasets",
        ["fingerprint"],
        unique=False,
    )

    op.create_table(
        "training_dataset_rows",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("training_dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mint", sa.Text(), nullable=False),
        sa.Column("launch_event_id", sa.BigInteger(), nullable=False),
        sa.Column("migration_event_id", sa.BigInteger(), nullable=True),
        sa.Column("provider_launched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("launch_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("label_cutoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("migrated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("migration_received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("feature_values", postgresql.JSONB(), nullable=False),
        sa.Column("missing_feature_keys", postgresql.JSONB(), nullable=False),
        sa.Column("feature_event_ids", postgresql.JSONB(), nullable=False),
        sa.Column("data_completeness", sa.Numeric(5, 4), nullable=False),
        sa.Column("fixed_label", sa.Boolean(), nullable=True),
        sa.Column("label_source", sa.String(length=32), nullable=True),
        sa.Column("disposition", sa.String(length=16), nullable=False),
        sa.Column("partition", sa.String(length=16), nullable=True),
        sa.Column("exclusion_codes", postgresql.JSONB(), nullable=False),
        sa.Column("exclusion_details", postgresql.JSONB(), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "disposition IN ('included', 'excluded')",
            name="training_dataset_rows_disposition",
        ),
        sa.CheckConstraint(
            "partition IS NULL OR partition IN ('train', 'validation', 'test')",
            name="training_dataset_rows_partition",
        ),
        sa.CheckConstraint(
            "(disposition = 'included' AND partition IS NOT NULL "
            "AND fixed_label IS NOT NULL) OR "
            "(disposition = 'excluded' AND partition IS NULL)",
            name="training_dataset_rows_shape",
        ),
        sa.CheckConstraint(
            "(disposition = 'included' AND jsonb_array_length(exclusion_codes) = 0) "
            "OR (disposition = 'excluded' AND jsonb_array_length(exclusion_codes) > 0)",
            name="training_dataset_rows_exclusion_shape",
        ),
        sa.CheckConstraint(
            "data_completeness >= 0 AND data_completeness <= 1",
            name="training_dataset_rows_completeness",
        ),
        sa.CheckConstraint(
            "observation_at > launch_observed_at AND label_cutoff_at > observation_at",
            name="training_dataset_rows_cutoff_order",
        ),
        sa.ForeignKeyConstraint(
            ["training_dataset_id"],
            ["training_datasets.id"],
            name="fk_training_dataset_rows_training_dataset_id_training_datasets",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["launch_event_id"],
            ["token_events.id"],
            name="fk_training_dataset_rows_launch_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["migration_event_id"],
            ["token_events.id"],
            name="fk_training_dataset_rows_migration_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_dataset_rows"),
        sa.UniqueConstraint(
            "training_dataset_id",
            "mint",
            name="uq_training_dataset_rows_dataset_mint",
        ),
    )
    op.create_index(
        "ix_training_dataset_rows_dataset_partition",
        "training_dataset_rows",
        ["training_dataset_id", "partition"],
        unique=False,
    )

    # Invariant: raw inputs, feature revisions, and finalized datasets are append-only.
    op.execute(
        """
        CREATE FUNCTION reject_causal_source_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'causal source rows are append-only';
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in ("token_events", "token_features"):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_causal_source_mutation()
            """
        )

    op.execute(
        """
        CREATE FUNCTION protect_training_dataset()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND OLD.finalized_at IS NULL
               AND NEW.finalized_at IS NOT NULL
               AND (to_jsonb(NEW) - 'finalized_at')
                   IS NOT DISTINCT FROM (to_jsonb(OLD) - 'finalized_at') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'training datasets are immutable after creation';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_datasets_immutable
        BEFORE UPDATE OR DELETE ON training_datasets
        FOR EACH ROW EXECUTE FUNCTION protect_training_dataset()
        """
    )
    op.execute(
        """
        CREATE FUNCTION protect_training_dataset_row()
        RETURNS trigger AS $$
        DECLARE
            parent_finalized_at timestamptz;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                SELECT finalized_at INTO parent_finalized_at
                FROM training_datasets
                WHERE id = NEW.training_dataset_id;
                IF parent_finalized_at IS NULL THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'training dataset rows are immutable after finalization';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_dataset_rows_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON training_dataset_rows
        FOR EACH ROW EXECUTE FUNCTION protect_training_dataset_row()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER trg_training_dataset_rows_immutable ON training_dataset_rows"
    )
    op.execute("DROP FUNCTION protect_training_dataset_row()")
    op.execute("DROP TRIGGER trg_training_datasets_immutable ON training_datasets")
    op.execute("DROP FUNCTION protect_training_dataset()")
    for table in ("token_features", "token_events"):
        op.execute(f"DROP TRIGGER trg_{table}_append_only ON {table}")
    op.execute("DROP FUNCTION reject_causal_source_mutation()")

    op.drop_index(
        "ix_training_dataset_rows_dataset_partition",
        table_name="training_dataset_rows",
    )
    op.drop_table("training_dataset_rows")
    op.drop_index("ix_training_datasets_fingerprint", table_name="training_datasets")
    op.drop_table("training_datasets")
    op.drop_index(
        "ix_ingestion_coverage_source_stream_connected",
        table_name="ingestion_coverage",
    )
    op.drop_table("ingestion_coverage")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_training_run_identity_update()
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
    op.drop_column("training_runs", "source_coverage_manifest")
    op.drop_column("training_runs", "source_watermark_received_at")
    op.drop_column("training_runs", "source_event_id_cutoff")

    op.drop_constraint(
        "uq_token_features_mint_window_schema_watermark",
        "token_features",
        type_="unique",
    )
    op.drop_column("token_features", "source_event_count")
    op.drop_column("token_features", "source_event_id_cutoff")
    op.create_unique_constraint(
        "uq_token_features_mint_window_schema",
        "token_features",
        ["mint", "feature_window_seconds", "feature_schema_version"],
    )

    op.drop_constraint(
        "uq_token_events_event_fingerprint",
        "token_events",
        type_="unique",
    )
    op.drop_column("token_events", "event_fingerprint")
    op.drop_column("token_events", "metadata_uri")
    op.drop_column("token_events", "token_symbol")
    op.drop_column("token_events", "token_name")
    op.drop_column("token_events", "creator_wallet")
