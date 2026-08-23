"""Add reproducible model artifacts and durable worker leases.

Revision ID: b4f8a2c7d901
Revises: 9b7e4d2a1c63
Create Date: 2026-08-21
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b4f8a2c7d901"
down_revision: Union[str, Sequence[str], None] = "9b7e4d2a1c63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "training_runs",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.add_column(
        "training_runs",
        sa.Column(
            "completion_contract_version",
            sa.String(length=32),
            server_default="model_artifact_v1",
            nullable=False,
        ),
    )
    op.execute(
        """
        UPDATE training_runs
        SET completion_contract_version = 'legacy_no_artifact_v0'
        WHERE status = 'succeeded'
        """
    )
    op.execute(
        """
        UPDATE training_runs
        SET attempt_count = GREATEST(attempt_count, 0)
        WHERE attempt_count < 0
        """
    )
    # Prior versions did not enforce complete lease tuples; release malformed work.
    op.execute(
        """
        UPDATE training_runs
        SET worker_id = NULL,
            lease_expires_at = NULL,
            heartbeat_at = NULL
        WHERE status != 'running'
           OR NOT (
                (worker_id IS NULL
                 AND lease_expires_at IS NULL
                 AND heartbeat_at IS NULL)
                OR
                (worker_id IS NOT NULL
                 AND lease_expires_at IS NOT NULL
                 AND heartbeat_at IS NOT NULL
                 AND lease_expires_at > heartbeat_at)
           )
        """
    )
    op.create_check_constraint(
        "training_runs_attempt_count_nonnegative",
        "training_runs",
        "attempt_count >= 0",
    )
    op.create_check_constraint(
        "training_runs_completion_contract_version",
        "training_runs",
        "completion_contract_version IN "
        "('legacy_no_artifact_v0', 'model_artifact_v1')",
    )
    op.create_check_constraint(
        "training_runs_lease_shape",
        "training_runs",
        "(worker_id IS NULL AND lease_expires_at IS NULL AND heartbeat_at IS NULL) OR "
        "(worker_id IS NOT NULL AND lease_expires_at IS NOT NULL "
        "AND heartbeat_at IS NOT NULL AND lease_expires_at > heartbeat_at)",
    )
    op.create_check_constraint(
        "training_runs_terminal_has_no_lease",
        "training_runs",
        "status NOT IN ('queued', 'succeeded', 'failed', 'cancelled') OR worker_id IS NULL",
    )
    op.create_index(
        "ix_training_runs_claimable",
        "training_runs",
        ["status", "next_attempt_at", "lease_expires_at", "created_at"],
        unique=False,
    )

    # Composite identities let PostgreSQL reject cross-run artifact references.
    op.create_unique_constraint(
        "uq_training_datasets_id_run",
        "training_datasets",
        ["id", "training_run_id"],
    )
    op.create_unique_constraint(
        "uq_training_dataset_rows_id_dataset",
        "training_dataset_rows",
        ["id", "training_dataset_id"],
    )

    op.create_table(
        "model_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("training_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("training_dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("artifact_schema_version", sa.String(length=32), nullable=False),
        sa.Column("model_family", sa.String(length=32), nullable=False),
        sa.Column("trainer_version", sa.String(length=64), nullable=False),
        sa.Column("preprocessing_version", sa.String(length=64), nullable=False),
        sa.Column("evaluator_version", sa.String(length=64), nullable=False),
        sa.Column("scoring_version", sa.String(length=64), nullable=False),
        sa.Column("serialization_format", sa.String(length=32), nullable=False),
        sa.Column("code_version", sa.String(length=64), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("feature_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("feature_schema_version", sa.String(length=32), nullable=False),
        sa.Column("selected_feature_keys", postgresql.JSONB(), nullable=False),
        sa.Column("model_payload", postgresql.JSONB(), nullable=False),
        sa.Column("preprocessing", postgresql.JSONB(), nullable=False),
        sa.Column("parameters", postgresql.JSONB(), nullable=False),
        sa.Column("normalized_model_spec", postgresql.JSONB(), nullable=False),
        sa.Column("training_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("runtime_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("decision_threshold", sa.Numeric(12, 10), nullable=False),
        sa.Column("prediction_set_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("evaluation_set_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("metrics_summary", postgresql.JSONB(), nullable=False),
        sa.Column("artifact_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "decision_threshold > 0 AND decision_threshold < 1",
            name="model_artifacts_decision_threshold",
        ),
        sa.ForeignKeyConstraint(
            ["training_dataset_id", "training_run_id"],
            ["training_datasets.id", "training_datasets.training_run_id"],
            name="fk_model_artifacts_dataset_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_artifacts"),
        sa.UniqueConstraint(
            "training_run_id",
            name="uq_model_artifacts_training_run_id",
        ),
        sa.UniqueConstraint(
            "training_dataset_id",
            name="uq_model_artifacts_training_dataset_id",
        ),
        sa.UniqueConstraint(
            "id",
            "training_dataset_id",
            name="uq_model_artifacts_id_dataset",
        ),
    )
    op.create_index(
        "ix_model_artifacts_fingerprint",
        "model_artifacts",
        ["artifact_fingerprint"],
        unique=False,
    )
    op.create_index(
        "ix_model_artifacts_created_at",
        "model_artifacts",
        ["created_at"],
        unique=False,
    )

    op.create_table(
        "model_predictions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("model_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("training_dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("training_dataset_row_id", sa.BigInteger(), nullable=False),
        sa.Column("partition", sa.String(length=16), nullable=False),
        sa.Column("fixed_label", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Numeric(20, 18), nullable=False),
        sa.Column("score_hex", sa.String(length=32), nullable=False),
        sa.Column("predicted_label", sa.Boolean(), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.Column("prediction_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "partition IN ('train', 'validation', 'test')",
            name="model_predictions_partition",
        ),
        sa.CheckConstraint(
            "score >= 0 AND score <= 1",
            name="model_predictions_score",
        ),
        sa.ForeignKeyConstraint(
            ["model_artifact_id", "training_dataset_id"],
            ["model_artifacts.id", "model_artifacts.training_dataset_id"],
            name="fk_model_predictions_artifact_dataset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["training_dataset_row_id", "training_dataset_id"],
            ["training_dataset_rows.id", "training_dataset_rows.training_dataset_id"],
            name="fk_model_predictions_row_dataset",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_predictions"),
        sa.UniqueConstraint(
            "model_artifact_id",
            "training_dataset_row_id",
            name="uq_model_predictions_artifact_row",
        ),
    )
    op.create_index(
        "ix_model_predictions_artifact_partition_score",
        "model_predictions",
        ["model_artifact_id", "partition", "score"],
        unique=False,
    )

    op.create_table(
        "artifact_evaluations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("model_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("partition", sa.String(length=16), nullable=False),
        sa.Column("evaluator_version", sa.String(length=64), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("positive_count", sa.Integer(), nullable=False),
        sa.Column("negative_count", sa.Integer(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("undefined_metrics", postgresql.JSONB(), nullable=False),
        sa.Column("prediction_set_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("evaluation_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "partition IN ('train', 'validation', 'test')",
            name="artifact_evaluations_partition",
        ),
        sa.CheckConstraint(
            "sample_count = positive_count + negative_count",
            name="artifact_evaluations_label_balance",
        ),
        sa.CheckConstraint(
            "sample_count >= 0 AND positive_count >= 0 AND negative_count >= 0",
            name="artifact_evaluations_counts_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["model_artifact_id"],
            ["model_artifacts.id"],
            name="fk_artifact_evaluations_model_artifact_id_model_artifacts",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_artifact_evaluations"),
        sa.UniqueConstraint(
            "model_artifact_id",
            "partition",
            name="uq_artifact_evaluations_artifact_partition",
        ),
    )
    op.create_index(
        "ix_artifact_evaluations_artifact_partition",
        "artifact_evaluations",
        ["model_artifact_id", "partition"],
        unique=False,
    )

    _create_artifact_guards()
    _replace_training_run_identity_guard(include_completion_contract=True)
    _replace_training_run_lifecycle_guard(
        require_artifact=True,
        include_attempt_guard=True,
    )
    op.execute(
        """
        CREATE FUNCTION enforce_training_run_insert_contract()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.completion_contract_version != 'model_artifact_v1'
               OR NEW.status != 'queued'
               OR NEW.stage != 'queued'
               OR NEW.progress != 0
               OR NEW.attempt_count != 0
               OR NEW.worker_id IS NOT NULL
               OR NEW.lease_expires_at IS NOT NULL
               OR NEW.heartbeat_at IS NOT NULL THEN
                RAISE EXCEPTION 'new training runs must use the current queued contract';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_runs_insert_contract
        BEFORE INSERT ON training_runs
        FOR EACH ROW EXECUTE FUNCTION enforce_training_run_insert_contract()
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_training_run_delete()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'training runs and their audit history cannot be deleted';
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_training_runs_no_delete
        BEFORE DELETE ON training_runs
        FOR EACH ROW EXECUTE FUNCTION reject_training_run_delete()
        """
    )


def _create_artifact_guards() -> None:
    op.execute(
        """
        CREATE FUNCTION protect_model_artifact_child()
        RETURNS trigger AS $$
        DECLARE
            parent_finalized_at timestamptz;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                SELECT finalized_at INTO parent_finalized_at
                FROM model_artifacts
                WHERE id = NEW.model_artifact_id
                FOR UPDATE;
                IF FOUND AND parent_finalized_at IS NULL THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'model artifact children are append-only before finalization';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in ("model_predictions", "artifact_evaluations"):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_immutable
            BEFORE INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION protect_model_artifact_child()
            """
        )

    op.execute(
        """
        CREATE FUNCTION protect_model_artifact()
        RETURNS trigger AS $$
        DECLARE
            dataset_record training_datasets%ROWTYPE;
            prediction_count bigint;
            evaluation_count bigint;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.finalized_at IS NOT NULL THEN
                    RAISE EXCEPTION 'model artifacts must begin as drafts';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP != 'UPDATE'
               OR OLD.finalized_at IS NOT NULL
               OR NEW.finalized_at IS NULL
               OR (to_jsonb(NEW) - 'finalized_at')
                  IS DISTINCT FROM (to_jsonb(OLD) - 'finalized_at') THEN
                RAISE EXCEPTION 'model artifacts are immutable except for finalization';
            END IF;

            SELECT dataset.* INTO dataset_record
            FROM training_datasets AS dataset
            JOIN training_runs AS run ON run.id = dataset.training_run_id
            WHERE dataset.id = NEW.training_dataset_id
              AND dataset.training_run_id = NEW.training_run_id
              AND dataset.finalized_at IS NOT NULL
              AND run.status = 'running'
              AND run.stage = 'persisting_artifact'
              AND run.completion_contract_version = 'model_artifact_v1'
              AND NEW.artifact_schema_version = run.completion_contract_version
              AND run.spec_hash = NEW.spec_hash
              AND run.feature_catalog_version = NEW.feature_catalog_version
              AND run.feature_schema_version = NEW.feature_schema_version
              AND run.normalized_spec->'model' = NEW.normalized_model_spec
              AND dataset.spec_hash = NEW.spec_hash
              AND dataset.fingerprint = NEW.dataset_fingerprint
              AND dataset.feature_catalog_version = NEW.feature_catalog_version
              AND dataset.feature_schema_version = NEW.feature_schema_version
              AND dataset.selected_feature_keys = NEW.selected_feature_keys;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'artifact identity does not match its finalized run dataset';
            END IF;

            SELECT COUNT(*) INTO prediction_count
            FROM model_predictions
            WHERE model_artifact_id = NEW.id;
            IF prediction_count != dataset_record.included_count THEN
                RAISE EXCEPTION 'artifact prediction count does not match dataset';
            END IF;
            IF EXISTS (
                SELECT 1
                FROM model_predictions AS prediction
                JOIN training_dataset_rows AS row
                  ON row.id = prediction.training_dataset_row_id
                 AND row.training_dataset_id = prediction.training_dataset_id
                WHERE prediction.model_artifact_id = NEW.id
                  AND (row.disposition != 'included'
                    OR prediction.partition IS DISTINCT FROM row.partition
                    OR prediction.fixed_label IS DISTINCT FROM row.fixed_label
                    OR prediction.row_hash IS DISTINCT FROM row.row_hash)
            ) THEN
                RAISE EXCEPTION 'artifact prediction does not match its frozen dataset row';
            END IF;
            IF (SELECT COUNT(*) FROM model_predictions
                WHERE model_artifact_id = NEW.id AND partition = 'train')
                  != dataset_record.train_count
               OR (SELECT COUNT(*) FROM model_predictions
                   WHERE model_artifact_id = NEW.id AND partition = 'validation')
                  != dataset_record.validation_count
               OR (SELECT COUNT(*) FROM model_predictions
                   WHERE model_artifact_id = NEW.id AND partition = 'test')
                  != dataset_record.test_count THEN
                RAISE EXCEPTION 'artifact prediction partitions do not match dataset';
            END IF;

            SELECT COUNT(*) INTO evaluation_count
            FROM artifact_evaluations
            WHERE model_artifact_id = NEW.id;
            IF evaluation_count != 3 OR EXISTS (
                SELECT 1
                FROM artifact_evaluations AS evaluation
                LEFT JOIN (
                    SELECT partition,
                           COUNT(*)::integer AS sample_count,
                           COUNT(*) FILTER (WHERE fixed_label)::integer AS positive_count,
                           COUNT(*) FILTER (WHERE NOT fixed_label)::integer AS negative_count
                    FROM model_predictions
                    WHERE model_artifact_id = NEW.id
                    GROUP BY partition
                ) AS expected USING (partition)
                WHERE evaluation.model_artifact_id = NEW.id
                  AND (evaluation.evaluator_version IS DISTINCT FROM NEW.evaluator_version
                    OR NEW.metrics_summary->evaluation.partition
                       IS DISTINCT FROM evaluation.metrics
                    OR evaluation.sample_count != COALESCE(expected.sample_count, 0)
                    OR evaluation.positive_count != COALESCE(expected.positive_count, 0)
                    OR evaluation.negative_count != COALESCE(expected.negative_count, 0))
            ) THEN
                RAISE EXCEPTION 'artifact evaluations do not match predictions';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_model_artifacts_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON model_artifacts
        FOR EACH ROW EXECUTE FUNCTION protect_model_artifact()
        """
    )
    op.execute(
        """
        CREATE FUNCTION require_finalized_model_artifact()
        RETURNS trigger AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM model_artifacts
                WHERE id = NEW.id AND finalized_at IS NULL
            ) THEN
                RAISE EXCEPTION 'model artifacts must be finalized before commit';
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_model_artifacts_finalized_by_commit
        AFTER INSERT OR UPDATE ON model_artifacts
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION require_finalized_model_artifact()
        """
    )


def _replace_training_run_identity_guard(*, include_completion_contract: bool) -> None:
    completion_guard = (
        "OR NEW.completion_contract_version "
        "IS DISTINCT FROM OLD.completion_contract_version"
        if include_completion_contract
        else ""
    )
    op.execute(
        f"""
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
               {completion_guard}
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'training run identity and specification are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )


def _replace_training_run_lifecycle_guard(
    *,
    require_artifact: bool,
    include_attempt_guard: bool,
) -> None:
    success_guard = """
            IF NEW.status = 'succeeded' AND NOT EXISTS (
                SELECT 1 FROM model_artifacts
                WHERE training_run_id = NEW.id AND finalized_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'successful training runs require a finalized model artifact';
            END IF;
    """ if require_artifact else ""
    if require_artifact:
        success_guard = success_guard.replace(
            "IF NEW.status = 'succeeded'",
            "IF NEW.status = 'succeeded' "
            "AND NEW.completion_contract_version = 'model_artifact_v1'",
        )
    attempt_guard = """
            IF NEW.attempt_count < OLD.attempt_count THEN
                RAISE EXCEPTION 'training run attempt count cannot decrease';
            END IF;
    """ if include_attempt_guard else ""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION reject_invalid_training_run_lifecycle_update()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.progress < OLD.progress THEN
                RAISE EXCEPTION 'training run progress cannot decrease';
            END IF;
            {attempt_guard}
            {success_guard}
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


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_training_runs_no_delete ON training_runs")
    op.execute("DROP FUNCTION reject_training_run_delete()")
    op.execute("DROP TRIGGER trg_training_runs_insert_contract ON training_runs")
    op.execute("DROP FUNCTION enforce_training_run_insert_contract()")
    _replace_training_run_lifecycle_guard(
        require_artifact=False,
        include_attempt_guard=False,
    )
    _replace_training_run_identity_guard(include_completion_contract=False)

    op.execute("DROP TRIGGER trg_model_artifacts_finalized_by_commit ON model_artifacts")
    op.execute("DROP FUNCTION require_finalized_model_artifact()")
    op.execute("DROP TRIGGER trg_model_artifacts_immutable ON model_artifacts")
    op.execute("DROP FUNCTION protect_model_artifact()")
    for table in ("artifact_evaluations", "model_predictions"):
        op.execute(f"DROP TRIGGER trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION protect_model_artifact_child()")

    op.drop_index(
        "ix_artifact_evaluations_artifact_partition",
        table_name="artifact_evaluations",
    )
    op.drop_table("artifact_evaluations")
    op.drop_index(
        "ix_model_predictions_artifact_partition_score",
        table_name="model_predictions",
    )
    op.drop_table("model_predictions")
    op.drop_index("ix_model_artifacts_created_at", table_name="model_artifacts")
    op.drop_index("ix_model_artifacts_fingerprint", table_name="model_artifacts")
    op.drop_table("model_artifacts")

    op.drop_constraint(
        "uq_training_dataset_rows_id_dataset",
        "training_dataset_rows",
        type_="unique",
    )
    op.drop_constraint(
        "uq_training_datasets_id_run",
        "training_datasets",
        type_="unique",
    )
    op.drop_index("ix_training_runs_claimable", table_name="training_runs")
    op.drop_constraint(
        "training_runs_terminal_has_no_lease",
        "training_runs",
        type_="check",
    )
    op.drop_constraint("training_runs_lease_shape", "training_runs", type_="check")
    op.drop_constraint(
        "training_runs_completion_contract_version",
        "training_runs",
        type_="check",
    )
    op.drop_constraint(
        "training_runs_attempt_count_nonnegative",
        "training_runs",
        type_="check",
    )
    op.drop_column("training_runs", "completion_contract_version")
    op.drop_column("training_runs", "next_attempt_at")
