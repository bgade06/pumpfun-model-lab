"""Add forward-only paper deployments and decision evidence.

Revision ID: d7a3e9c1b205
Revises: c6d1e8f2a904
Create Date: 2026-08-22
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d7a3e9c1b205"
down_revision: Union[str, Sequence[str], None] = "c6d1e8f2a904"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Step 6 froze drafts completely; Step 7 replaces that trigger with a strict
    # lifecycle projection while retaining immutable deployment identity.
    op.execute("DROP TRIGGER trg_paper_runs_immutable ON paper_runs")
    op.drop_constraint("paper_runs_step6_status", "paper_runs", type_="check")
    op.add_column("paper_runs", sa.Column("activation_event_id_cutoff", sa.BigInteger()))
    op.add_column("paper_runs", sa.Column("activated_at", sa.DateTime(timezone=True)))
    op.add_column("paper_runs", sa.Column("paused_at", sa.DateTime(timezone=True)))
    op.add_column("paper_runs", sa.Column("stopped_at", sa.DateTime(timezone=True)))
    op.add_column(
        "paper_runs",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "paper_runs_status",
        "paper_runs",
        "status IN ('draft', 'active', 'paused', 'stopping', 'stopped')",
    )
    op.create_check_constraint(
        "paper_runs_activation_shape",
        "paper_runs",
        "(status = 'draft' AND activation_event_id_cutoff IS NULL AND activated_at IS NULL) OR "
        "(status != 'draft' AND activation_event_id_cutoff IS NOT NULL "
        "AND activated_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "paper_runs_pause_order",
        "paper_runs",
        "paused_at IS NULL OR paused_at >= activated_at",
    )
    op.create_check_constraint(
        "paper_runs_stop_shape",
        "paper_runs",
        "(status = 'stopped' AND stopped_at IS NOT NULL AND stopped_at >= activated_at) OR "
        "(status != 'stopped' AND stopped_at IS NULL)",
    )

    op.create_table(
        "paper_run_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=16)),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("message", sa.String(length=500)),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["paper_run_id"],
            ["paper_runs.id"],
            name="fk_paper_run_events_paper_run_id_paper_runs",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_run_events"),
    )
    op.create_index(
        "ix_paper_run_events_run_created",
        "paper_run_events",
        ["paper_run_id", "created_at"],
    )

    op.create_table(
        "paper_candidates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("launch_event_id", sa.BigInteger(), nullable=False),
        sa.Column("mint", sa.Text(), nullable=False),
        sa.Column("launch_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "observation_due_at > launch_observed_at",
            name="paper_candidates_observation_order",
        ),
        sa.ForeignKeyConstraint(
            ["launch_event_id"],
            ["token_events.id"],
            name="fk_paper_candidates_launch_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_run_id"],
            ["paper_runs.id"],
            name="fk_paper_candidates_paper_run_id_paper_runs",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_candidates"),
        sa.UniqueConstraint("id", "paper_run_id", name="uq_paper_candidates_id_run"),
        sa.UniqueConstraint(
            "paper_run_id",
            "launch_event_id",
            name="uq_paper_candidates_run_launch",
        ),
        sa.UniqueConstraint("paper_run_id", "mint", name="uq_paper_candidates_run_mint"),
    )
    op.create_index(
        "ix_paper_candidates_run_due",
        "paper_candidates",
        ["paper_run_id", "observation_due_at"],
    )

    op.create_table(
        "paper_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_position_id", postgresql.UUID(as_uuid=True)),
        sa.Column("quote_event_id", sa.BigInteger()),
        sa.Column("decision_schema_version", sa.String(length=32), nullable=False),
        sa.Column("artifact_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("strategy_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("feature_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("feature_schema_version", sa.String(length=32), nullable=False),
        sa.Column("feature_event_id_cutoff", sa.BigInteger(), nullable=False),
        sa.Column("feature_event_ids", postgresql.JSONB(), nullable=False),
        sa.Column("feature_values", postgresql.JSONB(), nullable=False),
        sa.Column("model_inputs", postgresql.JSONB(), nullable=False),
        sa.Column("missing_feature_keys", postgresql.JSONB(), nullable=False),
        sa.Column("data_completeness", sa.Numeric(5, 4), nullable=False),
        sa.Column("score", sa.Numeric(20, 18), nullable=False),
        sa.Column("score_hex", sa.String(length=32), nullable=False),
        sa.Column("score_threshold", sa.Numeric(20, 18), nullable=False),
        sa.Column("gate_results", postgresql.JSONB(), nullable=False),
        sa.Column("data_health", postgresql.JSONB(), nullable=False),
        sa.Column("execution_quote", postgresql.JSONB()),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("rejection_reasons", postgresql.JSONB(), nullable=False),
        sa.Column("decision_hash", sa.String(length=64), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('entered', 'rejected')",
            name="paper_decisions_decision",
        ),
        sa.CheckConstraint(
            "score >= 0 AND score <= 1 AND score_threshold > 0 AND score_threshold < 1",
            name="paper_decisions_score_bounds",
        ),
        sa.CheckConstraint(
            "data_completeness >= 0 AND data_completeness <= 1",
            name="paper_decisions_completeness",
        ),
        sa.CheckConstraint(
            "feature_event_id_cutoff >= 0",
            name="paper_decisions_feature_cutoff",
        ),
        sa.CheckConstraint(
            "(decision = 'entered' AND paper_position_id IS NOT NULL "
            "AND jsonb_array_length(rejection_reasons) = 0) OR "
            "(decision = 'rejected' AND paper_position_id IS NULL "
            "AND jsonb_array_length(rejection_reasons) > 0)",
            name="paper_decisions_outcome_shape",
        ),
        sa.ForeignKeyConstraint(
            ["model_artifact_id"],
            ["model_artifacts.id"],
            name="fk_paper_decisions_model_artifact_id_model_artifacts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_candidate_id", "paper_run_id"],
            ["paper_candidates.id", "paper_candidates.paper_run_id"],
            name="fk_paper_decisions_candidate_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_run_id", "strategy_version_id"],
            ["paper_runs.id", "paper_runs.strategy_version_id"],
            name="fk_paper_decisions_run_strategy",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_decisions_position_run_strategy",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["quote_event_id"],
            ["token_events.id"],
            name="fk_paper_decisions_quote_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_decisions"),
        sa.UniqueConstraint("paper_candidate_id", name="uq_paper_decisions_candidate"),
    )
    op.create_index(
        "ix_paper_decisions_run_decided",
        "paper_decisions",
        ["paper_run_id", "decided_at"],
    )
    op.create_index(
        "ix_paper_decisions_run_score",
        "paper_decisions",
        ["paper_run_id", "score"],
    )

    _create_guards()


def _create_guards() -> None:
    op.execute(
        """
        CREATE FUNCTION protect_paper_run_lifecycle()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'paper runs cannot be deleted';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.client_request_id IS DISTINCT FROM OLD.client_request_id
               OR NEW.name IS DISTINCT FROM OLD.name
               OR NEW.strategy_id IS DISTINCT FROM OLD.strategy_id
               OR NEW.strategy_version_id IS DISTINCT FROM OLD.strategy_version_id
               OR NEW.model_artifact_id IS DISTINCT FROM OLD.model_artifact_id
               OR NEW.run_schema_version IS DISTINCT FROM OLD.run_schema_version
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'paper run identity is immutable';
            END IF;
            IF NOT (
                (OLD.status = 'draft' AND NEW.status = 'active') OR
                (OLD.status = 'active' AND NEW.status IN ('paused', 'stopping')) OR
                (OLD.status = 'paused' AND NEW.status IN ('active', 'stopping')) OR
                (OLD.status = 'stopping' AND NEW.status = 'stopped')
            ) THEN
                RAISE EXCEPTION 'invalid paper run transition from % to %', OLD.status, NEW.status;
            END IF;
            IF OLD.status = 'draft' THEN
                IF NEW.activation_event_id_cutoff IS NULL OR NEW.activated_at IS NULL THEN
                    RAISE EXCEPTION 'activation requires an event cutoff and timestamp';
                END IF;
            ELSIF NEW.activation_event_id_cutoff IS DISTINCT FROM OLD.activation_event_id_cutoff
               OR NEW.activated_at IS DISTINCT FROM OLD.activated_at THEN
                RAISE EXCEPTION 'paper activation identity is immutable';
            END IF;
            IF NEW.updated_at < OLD.updated_at THEN
                RAISE EXCEPTION 'paper run lifecycle cannot move backward';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_paper_runs_lifecycle_guard
        BEFORE UPDATE OR DELETE ON paper_runs
        FOR EACH ROW EXECUTE FUNCTION protect_paper_run_lifecycle()
        """
    )
    for table in ("paper_run_events", "paper_candidates", "paper_decisions"):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_paper_immutable_mutation()
            """
        )


def downgrade() -> None:
    for table in reversed(("paper_run_events", "paper_candidates", "paper_decisions")):
        op.execute(f"DROP TRIGGER trg_{table}_immutable ON {table}")
    op.execute("DROP TRIGGER trg_paper_runs_lifecycle_guard ON paper_runs")
    op.execute("DROP FUNCTION protect_paper_run_lifecycle()")

    op.drop_index("ix_paper_decisions_run_score", table_name="paper_decisions")
    op.drop_index("ix_paper_decisions_run_decided", table_name="paper_decisions")
    op.drop_table("paper_decisions")
    op.drop_index("ix_paper_candidates_run_due", table_name="paper_candidates")
    op.drop_table("paper_candidates")
    op.drop_index("ix_paper_run_events_run_created", table_name="paper_run_events")
    op.drop_table("paper_run_events")

    for name in (
        "paper_runs_stop_shape",
        "paper_runs_pause_order",
        "paper_runs_activation_shape",
        "paper_runs_status",
    ):
        op.drop_constraint(name, "paper_runs", type_="check")
    for column in (
        "updated_at",
        "stopped_at",
        "paused_at",
        "activated_at",
        "activation_event_id_cutoff",
    ):
        op.drop_column("paper_runs", column)
    op.create_check_constraint("paper_runs_step6_status", "paper_runs", "status = 'draft'")
    op.execute(
        """
        CREATE TRIGGER trg_paper_runs_immutable
        BEFORE UPDATE OR DELETE ON paper_runs
        FOR EACH ROW EXECUTE FUNCTION reject_paper_immutable_mutation()
        """
    )
