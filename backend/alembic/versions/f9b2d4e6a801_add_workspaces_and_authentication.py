"""Add workspace ownership, API-key authentication, and actor audit.

Revision ID: f9b2d4e6a801
Revises: d7a3e9c1b205
Create Date: 2026-08-22
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f9b2d4e6a801"
down_revision: Union[str, Sequence[str], None] = "d7a3e9c1b205"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_WORKSPACE_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_USER_ID = "00000000-0000-4000-8000-000000000002"


def upgrade() -> None:
    _create_identity_tables()
    _seed_development_identity()
    _scope_product_roots()
    _replace_guards()
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION reject_paper_immutable_mutation()
        """
    )


def _create_identity_tables() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_table(
        "workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
        sa.UniqueConstraint("slug", name="uq_workspaces_slug"),
    )
    op.create_table(
        "workspace_memberships",
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer')",
            name="workspace_memberships_role",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_workspace_memberships_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_memberships_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "workspace_id",
            "user_id",
            name="pk_workspace_memberships",
        ),
    )
    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_api_keys_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_api_keys"),
        sa.UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
    )
    op.create_index("ix_api_keys_user_active", "api_keys", ["user_id", "revoked_at"])
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("api_key_id", postgresql.UUID(as_uuid=True)),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=80), nullable=False),
        sa.Column("resource_id", sa.String(length=128)),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_audit_events_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["api_keys.id"],
            name="fk_audit_events_api_key_id_api_keys",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_audit_events_workspace_id_workspaces",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
    )
    op.create_index(
        "ix_audit_events_workspace_created",
        "audit_events",
        ["workspace_id", "created_at"],
    )


def _seed_development_identity() -> None:
    op.execute(
        sa.text(
            "INSERT INTO users (id, email, display_name, is_active) "
            "VALUES (CAST(:user_id AS uuid), "
            "'local@pumpfun.invalid', 'Local developer', true)"
        ).bindparams(user_id=DEFAULT_USER_ID)
    )
    op.execute(
        sa.text(
            "INSERT INTO workspaces (id, slug, name) "
            "VALUES (CAST(:workspace_id AS uuid), 'local', 'Local workspace')"
        ).bindparams(workspace_id=DEFAULT_WORKSPACE_ID)
    )
    op.execute(
        sa.text(
            "INSERT INTO workspace_memberships (workspace_id, user_id, role) "
            "VALUES (CAST(:workspace_id AS uuid), CAST(:user_id AS uuid), 'owner')"
        ).bindparams(workspace_id=DEFAULT_WORKSPACE_ID, user_id=DEFAULT_USER_ID)
    )


def _workspace_column(table: str) -> None:
    op.add_column(
        table,
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text(f"'{DEFAULT_WORKSPACE_ID}'::uuid"),
            nullable=False,
        ),
    )
    op.alter_column(table, "workspace_id", server_default=None)
    op.create_foreign_key(
        f"fk_{table}_workspace_id_workspaces",
        table,
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def _scope_product_roots() -> None:
    _workspace_column("training_runs")
    op.drop_constraint(
        "uq_training_runs_client_request_id",
        "training_runs",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_training_runs_workspace_request",
        "training_runs",
        ["workspace_id", "client_request_id"],
    )

    _workspace_column("strategies")
    op.drop_constraint("uq_strategies_client_request_id", "strategies", type_="unique")
    op.create_unique_constraint(
        "uq_strategies_id_workspace",
        "strategies",
        ["id", "workspace_id"],
    )
    op.create_unique_constraint(
        "uq_strategies_workspace_request",
        "strategies",
        ["workspace_id", "client_request_id"],
    )

    # The paper-run identity FK depends on the strategy-version unique index.
    op.drop_constraint(
        "fk_paper_runs_strategy_version_identity",
        "paper_runs",
        type_="foreignkey",
    )
    _workspace_column("strategy_versions")
    op.drop_constraint(
        "fk_strategy_versions_strategy_id_strategies",
        "strategy_versions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_strategy_versions_client_request_id",
        "strategy_versions",
        type_="unique",
    )
    op.drop_constraint(
        "uq_strategy_versions_id_strategy_artifact",
        "strategy_versions",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_strategy_versions_id_strategy_artifact",
        "strategy_versions",
        ["id", "strategy_id", "model_artifact_id", "workspace_id"],
    )
    op.create_unique_constraint(
        "uq_strategy_versions_workspace_request",
        "strategy_versions",
        ["workspace_id", "client_request_id"],
    )
    op.create_foreign_key(
        "fk_strategy_versions_strategy_workspace",
        "strategy_versions",
        "strategies",
        ["strategy_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )

    _workspace_column("paper_runs")
    op.add_column("paper_runs", sa.Column("worker_id", sa.String(length=128)))
    op.add_column(
        "paper_runs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "paper_runs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "paper_runs",
        sa.Column(
            "lease_generation",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.alter_column("paper_runs", "lease_generation", server_default=None)
    op.create_check_constraint(
        "paper_runs_lease_shape",
        "paper_runs",
        "(worker_id IS NULL AND lease_expires_at IS NULL AND heartbeat_at IS NULL) OR "
        "(worker_id IS NOT NULL AND lease_expires_at IS NOT NULL "
        "AND heartbeat_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "paper_runs_lease_generation_nonnegative",
        "paper_runs",
        "lease_generation >= 0",
    )
    op.create_index(
        "ix_paper_runs_claim",
        "paper_runs",
        ["status", "lease_expires_at", "created_at"],
    )
    op.drop_constraint("uq_paper_runs_client_request_id", "paper_runs", type_="unique")
    op.create_unique_constraint(
        "uq_paper_runs_workspace_request",
        "paper_runs",
        ["workspace_id", "client_request_id"],
    )
    op.create_foreign_key(
        "fk_paper_runs_strategy_version_identity",
        "paper_runs",
        "strategy_versions",
        ["strategy_version_id", "strategy_id", "model_artifact_id", "workspace_id"],
        ["id", "strategy_id", "model_artifact_id", "workspace_id"],
        ondelete="RESTRICT",
    )


def _replace_guards() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_training_run_identity_update()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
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
        CREATE OR REPLACE FUNCTION protect_strategy_version()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1
                    FROM model_artifacts artifact
                    JOIN training_runs run ON run.id = artifact.training_run_id
                    WHERE artifact.id = NEW.model_artifact_id
                      AND artifact.finalized_at IS NOT NULL
                      AND run.workspace_id = NEW.workspace_id
                ) THEN
                    RAISE EXCEPTION 'strategy versions require a finalized workspace artifact';
                END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'strategy versions are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION protect_paper_run_lifecycle()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'paper runs cannot be deleted';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
               OR NEW.client_request_id IS DISTINCT FROM OLD.client_request_id
               OR NEW.name IS DISTINCT FROM OLD.name
               OR NEW.strategy_id IS DISTINCT FROM OLD.strategy_id
               OR NEW.strategy_version_id IS DISTINCT FROM OLD.strategy_version_id
               OR NEW.model_artifact_id IS DISTINCT FROM OLD.model_artifact_id
               OR NEW.run_schema_version IS DISTINCT FROM OLD.run_schema_version
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'paper run identity is immutable';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                    (OLD.status = 'draft' AND NEW.status = 'active') OR
                    (OLD.status = 'active' AND NEW.status IN ('paused', 'stopping')) OR
                    (OLD.status = 'paused' AND NEW.status IN ('active', 'stopping')) OR
                    (OLD.status = 'stopping' AND NEW.status = 'stopped')
                ) THEN
                RAISE EXCEPTION 'invalid paper run transition from % to %', OLD.status, NEW.status;
            END IF;
            IF OLD.status = 'draft' AND NEW.status = 'active' THEN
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


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_audit_events_immutable ON audit_events")

    op.drop_index("ix_paper_runs_claim", table_name="paper_runs")
    op.drop_constraint(
        "paper_runs_lease_generation_nonnegative",
        "paper_runs",
        type_="check",
    )
    op.drop_constraint("paper_runs_lease_shape", "paper_runs", type_="check")
    op.drop_column("paper_runs", "lease_generation")
    op.drop_column("paper_runs", "heartbeat_at")
    op.drop_column("paper_runs", "lease_expires_at")
    op.drop_column("paper_runs", "worker_id")

    op.drop_constraint(
        "fk_paper_runs_strategy_version_identity",
        "paper_runs",
        type_="foreignkey",
    )
    op.drop_constraint("uq_paper_runs_workspace_request", "paper_runs", type_="unique")
    op.create_unique_constraint(
        "uq_paper_runs_client_request_id",
        "paper_runs",
        ["client_request_id"],
    )
    op.drop_constraint(
        "fk_paper_runs_workspace_id_workspaces",
        "paper_runs",
        type_="foreignkey",
    )
    op.drop_column("paper_runs", "workspace_id")

    op.drop_constraint(
        "fk_strategy_versions_strategy_workspace",
        "strategy_versions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_strategy_versions_workspace_request",
        "strategy_versions",
        type_="unique",
    )
    op.drop_constraint(
        "uq_strategy_versions_id_strategy_artifact",
        "strategy_versions",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_strategy_versions_id_strategy_artifact",
        "strategy_versions",
        ["id", "strategy_id", "model_artifact_id"],
    )
    op.create_unique_constraint(
        "uq_strategy_versions_client_request_id",
        "strategy_versions",
        ["client_request_id"],
    )
    op.drop_constraint(
        "fk_strategy_versions_workspace_id_workspaces",
        "strategy_versions",
        type_="foreignkey",
    )
    op.drop_column("strategy_versions", "workspace_id")
    op.create_foreign_key(
        "fk_strategy_versions_strategy_id_strategies",
        "strategy_versions",
        "strategies",
        ["strategy_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_paper_runs_strategy_version_identity",
        "paper_runs",
        "strategy_versions",
        ["strategy_version_id", "strategy_id", "model_artifact_id"],
        ["id", "strategy_id", "model_artifact_id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("uq_strategies_workspace_request", "strategies", type_="unique")
    op.drop_constraint("uq_strategies_id_workspace", "strategies", type_="unique")
    op.create_unique_constraint(
        "uq_strategies_client_request_id",
        "strategies",
        ["client_request_id"],
    )
    op.drop_constraint(
        "fk_strategies_workspace_id_workspaces",
        "strategies",
        type_="foreignkey",
    )
    op.drop_column("strategies", "workspace_id")

    op.drop_constraint(
        "uq_training_runs_workspace_request",
        "training_runs",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_training_runs_client_request_id",
        "training_runs",
        ["client_request_id"],
    )
    op.drop_constraint(
        "fk_training_runs_workspace_id_workspaces",
        "training_runs",
        type_="foreignkey",
    )
    op.drop_column("training_runs", "workspace_id")

    _restore_pre_workspace_guards()
    op.drop_index("ix_audit_events_workspace_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_api_keys_user_active", table_name="api_keys")
    op.drop_table("api_keys")
    op.drop_table("workspace_memberships")
    op.drop_table("workspaces")
    op.drop_table("users")


def _restore_pre_workspace_guards() -> None:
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
    op.execute(
        """
        CREATE OR REPLACE FUNCTION protect_strategy_version()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM model_artifacts
                    WHERE id = NEW.model_artifact_id AND finalized_at IS NOT NULL
                ) THEN
                    RAISE EXCEPTION 'strategy versions require a finalized model artifact';
                END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'strategy versions are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION protect_paper_run_lifecycle()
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
