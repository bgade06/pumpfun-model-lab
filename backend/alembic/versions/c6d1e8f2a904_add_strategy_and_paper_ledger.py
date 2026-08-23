"""Add immutable strategy versions and the run-scoped paper ledger.

Revision ID: c6d1e8f2a904
Revises: b4f8a2c7d901
Create Date: 2026-08-22
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c6d1e8f2a904"
down_revision: Union[str, Sequence[str], None] = "b4f8a2c7d901"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "strategies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_strategies"),
        sa.UniqueConstraint(
            "client_request_id",
            name="uq_strategies_client_request_id",
        ),
    )
    op.create_table(
        "strategy_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("model_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_schema_version", sa.String(length=32), nullable=False),
        sa.Column("feature_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("feature_schema_version", sa.String(length=32), nullable=False),
        sa.Column("normalized_spec", postgresql.JSONB(), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("version_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("version > 0", name="strategy_versions_version_positive"),
        sa.ForeignKeyConstraint(
            ["model_artifact_id"],
            ["model_artifacts.id"],
            name="fk_strategy_versions_model_artifact_id_model_artifacts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"],
            ["strategies.id"],
            name="fk_strategy_versions_strategy_id_strategies",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_strategy_versions"),
        sa.UniqueConstraint(
            "client_request_id",
            name="uq_strategy_versions_client_request_id",
        ),
        sa.UniqueConstraint(
            "strategy_id",
            "version",
            name="uq_strategy_versions_strategy_version",
        ),
        sa.UniqueConstraint(
            "id",
            "strategy_id",
            "model_artifact_id",
            name="uq_strategy_versions_id_strategy_artifact",
        ),
    )
    op.create_index(
        "ix_strategy_versions_fingerprint",
        "strategy_versions",
        ["version_fingerprint"],
        unique=False,
    )
    op.create_index(
        "ix_strategy_versions_strategy_created",
        "strategy_versions",
        ["strategy_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "paper_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("strategy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_schema_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("status = 'draft'", name="paper_runs_step6_status"),
        sa.ForeignKeyConstraint(
            ["strategy_version_id", "strategy_id", "model_artifact_id"],
            [
                "strategy_versions.id",
                "strategy_versions.strategy_id",
                "strategy_versions.model_artifact_id",
            ],
            name="fk_paper_runs_strategy_version_identity",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_runs"),
        sa.UniqueConstraint(
            "client_request_id",
            name="uq_paper_runs_client_request_id",
        ),
        sa.UniqueConstraint(
            "id",
            "strategy_version_id",
            name="uq_paper_runs_id_strategy_version",
        ),
    )
    op.create_index(
        "ix_paper_runs_strategy_created",
        "paper_runs",
        ["strategy_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "paper_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("base_currency", sa.String(length=8), server_default="SOL", nullable=False),
        sa.Column("initial_cash_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("base_currency = 'SOL'", name="paper_accounts_base_currency"),
        sa.CheckConstraint(
            "initial_cash_sol > 0",
            name="paper_accounts_initial_cash_positive",
        ),
        sa.ForeignKeyConstraint(
            ["paper_run_id"],
            ["paper_runs.id"],
            name="fk_paper_accounts_paper_run_id_paper_runs",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_accounts"),
        sa.UniqueConstraint(
            "paper_run_id",
            name="uq_paper_accounts_paper_run_id",
        ),
        sa.UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_accounts_id_run",
        ),
    )

    op.create_table(
        "paper_positions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mint", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_quote_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_source_event_id", sa.BigInteger(), nullable=True),
        sa.Column("initial_quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("remaining_quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("total_cost_basis_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column(
            "realized_pnl_sol",
            sa.Numeric(38, 18),
            server_default="0",
            nullable=False,
        ),
        sa.Column("peak_price_sol_per_token", sa.Numeric(38, 18), nullable=False),
        sa.Column("trailing_armed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "completed_take_profit_steps",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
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
        sa.CheckConstraint(
            "status IN ('open', 'closed')",
            name="paper_positions_status",
        ),
        sa.CheckConstraint(
            "initial_quantity > 0 AND remaining_quantity >= 0 "
            "AND remaining_quantity <= initial_quantity",
            name="paper_positions_quantity_bounds",
        ),
        sa.CheckConstraint(
            "total_cost_basis_sol > 0",
            name="paper_positions_cost_basis_positive",
        ),
        sa.CheckConstraint(
            "peak_price_sol_per_token > 0",
            name="paper_positions_peak_price_positive",
        ),
        sa.CheckConstraint(
            "completed_take_profit_steps >= 0",
            name="paper_positions_take_profit_steps_nonnegative",
        ),
        sa.CheckConstraint(
            "trailing_armed_at IS NULL OR trailing_armed_at >= opened_at",
            name="paper_positions_trailing_arm_order",
        ),
        sa.CheckConstraint(
            "last_quote_observed_at <= updated_at",
            name="paper_positions_quote_cutoff_order",
        ),
        sa.CheckConstraint(
            "(status = 'open' AND remaining_quantity > 0 AND closed_at IS NULL) OR "
            "(status = 'closed' AND remaining_quantity = 0 AND closed_at IS NOT NULL "
            "AND closed_at >= opened_at)",
            name="paper_positions_lifecycle_shape",
        ),
        sa.ForeignKeyConstraint(
            ["paper_run_id", "strategy_version_id"],
            ["paper_runs.id", "paper_runs.strategy_version_id"],
            name="fk_paper_positions_run_strategy_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["last_source_event_id"],
            ["token_events.id"],
            name="fk_paper_positions_last_source_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_positions"),
        sa.UniqueConstraint(
            "id",
            "paper_run_id",
            "strategy_version_id",
            name="uq_paper_positions_id_run_strategy",
        ),
    )
    op.create_index(
        "ix_paper_positions_run_status",
        "paper_positions",
        ["paper_run_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_paper_positions_open_run_mint",
        "paper_positions",
        ["paper_run_id", "mint"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        "paper_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_position_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("order_type", sa.String(length=16), server_default="market", nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("requested_notional_sol", sa.Numeric(38, 18), nullable=True),
        sa.Column("requested_quantity", sa.Numeric(38, 18), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("side IN ('buy', 'sell')", name="paper_orders_side"),
        sa.CheckConstraint("order_type = 'market'", name="paper_orders_type"),
        sa.CheckConstraint(
            "reason IN ('entry', 'hard_stop', 'trailing_stop', 'max_hold', 'manual') "
            "OR reason ~ '^take_profit_[1-8]$'",
            name="paper_orders_reason",
        ),
        sa.CheckConstraint(
            "(side = 'buy' AND requested_notional_sol > 0 "
            "AND requested_quantity IS NULL) OR "
            "(side = 'sell' AND requested_quantity > 0 "
            "AND requested_notional_sol IS NULL)",
            name="paper_orders_request_shape",
        ),
        sa.ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_orders_position_run_strategy",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_orders"),
        sa.UniqueConstraint(
            "paper_run_id",
            "client_order_id",
            name="uq_paper_orders_run_client_order",
        ),
        sa.UniqueConstraint(
            "id",
            "paper_run_id",
            "paper_position_id",
            "strategy_version_id",
            "side",
            name="uq_paper_orders_fill_identity",
        ),
    )
    op.create_index(
        "ix_paper_orders_run_submitted",
        "paper_orders",
        ["paper_run_id", "submitted_at"],
        unique=False,
    )

    op.create_table(
        "paper_fills",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_position_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fill_sequence", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("source_event_id", sa.BigInteger(), nullable=True),
        sa.Column("reference_price_sol_per_token", sa.Numeric(38, 18), nullable=False),
        sa.Column("execution_price_sol_per_token", sa.Numeric(38, 18), nullable=False),
        sa.Column("quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("gross_notional_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("quote_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("side IN ('buy', 'sell')", name="paper_fills_side"),
        sa.CheckConstraint("fill_sequence > 0", name="paper_fills_sequence_positive"),
        sa.CheckConstraint(
            "reference_price_sol_per_token > 0 "
            "AND execution_price_sol_per_token > 0",
            name="paper_fills_prices_positive",
        ),
        sa.CheckConstraint(
            "(side = 'buy' AND execution_price_sol_per_token >= "
            "reference_price_sol_per_token) OR "
            "(side = 'sell' AND execution_price_sol_per_token <= "
            "reference_price_sol_per_token)",
            name="paper_fills_adverse_execution",
        ),
        sa.CheckConstraint(
            "quantity > 0 AND gross_notional_sol > 0",
            name="paper_fills_amounts_positive",
        ),
        sa.CheckConstraint(
            "occurred_at >= quote_observed_at",
            name="paper_fills_quote_time_order",
        ),
        sa.ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_fills_account_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
            ["source_event_id"],
            ["token_events.id"],
            name="fk_paper_fills_source_event_id_token_events",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_fills"),
        sa.UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_fills_id_run",
        ),
        sa.UniqueConstraint(
            "paper_order_id",
            "fill_sequence",
            name="uq_paper_fills_order_sequence",
        ),
    )
    op.create_index(
        "ix_paper_fills_run_occurred",
        "paper_fills",
        ["paper_run_id", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "paper_fill_costs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_fill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cost_type", sa.String(length=24), nullable=False),
        sa.Column("amount_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("is_embedded", sa.Boolean(), nullable=False),
        sa.Column("calculation_basis", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "cost_type IN ('trading_fee', 'slippage', 'priority_fee')",
            name="paper_fill_costs_type",
        ),
        sa.CheckConstraint(
            "amount_sol >= 0",
            name="paper_fill_costs_amount_nonnegative",
        ),
        sa.CheckConstraint(
            "is_embedded = (cost_type = 'slippage')",
            name="paper_fill_costs_embedded_shape",
        ),
        sa.ForeignKeyConstraint(
            ["paper_fill_id", "paper_run_id"],
            ["paper_fills.id", "paper_fills.paper_run_id"],
            name="fk_paper_fill_costs_fill_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_fill_costs"),
        sa.UniqueConstraint(
            "paper_fill_id",
            "cost_type",
            name="uq_paper_fill_costs_fill_type",
        ),
    )

    op.create_table(
        "paper_cash_ledger_entries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_fill_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entry_key", sa.String(length=128), nullable=False),
        sa.Column("entry_type", sa.String(length=24), nullable=False),
        sa.Column("amount_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "entry_type IN ('initial_deposit', 'trade', 'trading_fee', 'priority_fee')",
            name="paper_cash_ledger_entries_type",
        ),
        sa.CheckConstraint(
            "amount_sol != 0",
            name="paper_cash_ledger_entries_amount_nonzero",
        ),
        sa.CheckConstraint(
            "(entry_type = 'initial_deposit' AND paper_fill_id IS NULL "
            "AND amount_sol > 0) OR "
            "(entry_type = 'trade' AND paper_fill_id IS NOT NULL) OR "
            "(entry_type IN ('trading_fee', 'priority_fee') "
            "AND paper_fill_id IS NOT NULL AND amount_sol < 0)",
            name="paper_cash_ledger_entries_shape",
        ),
        sa.ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_cash_ledger_entries_account_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_fill_id", "paper_run_id"],
            ["paper_fills.id", "paper_fills.paper_run_id"],
            name="fk_paper_cash_ledger_entries_fill_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_cash_ledger_entries"),
        sa.UniqueConstraint(
            "paper_account_id",
            "entry_key",
            name="uq_paper_cash_ledger_entries_account_key",
        ),
    )
    op.create_index(
        "ix_paper_cash_ledger_entries_account_occurred",
        "paper_cash_ledger_entries",
        ["paper_account_id", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "paper_equity_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("source_event_id_cutoff", sa.BigInteger(), nullable=False),
        sa.Column("cash_balance_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("gross_exposure_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("equity_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("realized_pnl_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("unrealized_pnl_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("cumulative_costs_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("open_position_count", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sequence > 0",
            name="paper_equity_snapshots_sequence_positive",
        ),
        sa.CheckConstraint(
            "source_event_id_cutoff >= 0",
            name="paper_equity_snapshots_cutoff_nonnegative",
        ),
        sa.CheckConstraint(
            "gross_exposure_sol >= 0 AND cumulative_costs_sol >= 0 "
            "AND open_position_count >= 0",
            name="paper_equity_snapshots_values_nonnegative",
        ),
        sa.CheckConstraint(
            "equity_sol = cash_balance_sol + gross_exposure_sol",
            name="paper_equity_snapshots_equity_balance",
        ),
        sa.ForeignKeyConstraint(
            ["paper_account_id", "paper_run_id"],
            ["paper_accounts.id", "paper_accounts.paper_run_id"],
            name="fk_paper_equity_snapshots_account_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_equity_snapshots"),
        sa.UniqueConstraint(
            "id",
            "paper_run_id",
            name="uq_paper_equity_snapshots_id_run",
        ),
        sa.UniqueConstraint(
            "paper_run_id",
            "sequence",
            name="uq_paper_equity_snapshots_run_sequence",
        ),
    )
    op.create_index(
        "ix_paper_equity_snapshots_run_observed",
        "paper_equity_snapshots",
        ["paper_run_id", "observed_at"],
        unique=False,
    )

    op.create_table(
        "paper_position_exposure_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("paper_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_equity_snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("paper_position_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mark_price_sol_per_token", sa.Numeric(38, 18), nullable=False),
        sa.Column("remaining_quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("market_value_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("remaining_cost_basis_sol", sa.Numeric(38, 18), nullable=False),
        sa.Column("unrealized_pnl_sol", sa.Numeric(38, 18), nullable=False),
        sa.CheckConstraint(
            "mark_price_sol_per_token > 0 AND remaining_quantity > 0 "
            "AND market_value_sol > 0 AND remaining_cost_basis_sol >= 0",
            name="paper_position_exposure_snapshot_values",
        ),
        sa.CheckConstraint(
            "unrealized_pnl_sol = market_value_sol - remaining_cost_basis_sol",
            name="paper_position_exposure_snapshot_pnl_balance",
        ),
        sa.ForeignKeyConstraint(
            ["paper_equity_snapshot_id", "paper_run_id"],
            ["paper_equity_snapshots.id", "paper_equity_snapshots.paper_run_id"],
            name="fk_paper_position_exposure_snapshot_equity_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paper_position_id", "paper_run_id", "strategy_version_id"],
            [
                "paper_positions.id",
                "paper_positions.paper_run_id",
                "paper_positions.strategy_version_id",
            ],
            name="fk_paper_position_exposure_snapshot_position_run_strategy",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_paper_position_exposure_snapshots"),
        sa.UniqueConstraint(
            "paper_equity_snapshot_id",
            "paper_position_id",
            name="uq_paper_position_exposure_snapshot_equity_position",
        ),
    )

    _create_strategy_and_ledger_guards()


def _create_strategy_and_ledger_guards() -> None:
    op.execute(
        """
        CREATE FUNCTION protect_strategy_version()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1
                    FROM model_artifacts
                    WHERE id = NEW.model_artifact_id
                      AND finalized_at IS NOT NULL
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
        CREATE TRIGGER trg_strategy_versions_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON strategy_versions
        FOR EACH ROW EXECUTE FUNCTION protect_strategy_version()
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_paper_immutable_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'paper ledger records are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in (
        "strategies",
        "paper_runs",
        "paper_accounts",
        "paper_orders",
        "paper_fills",
        "paper_fill_costs",
        "paper_cash_ledger_entries",
        "paper_equity_snapshots",
        "paper_position_exposure_snapshots",
    ):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_paper_immutable_mutation()
            """
        )
    op.execute(
        """
        CREATE FUNCTION protect_paper_position_projection()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR OLD.status = 'closed' THEN
                RAISE EXCEPTION 'paper positions cannot be deleted or changed after close';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.paper_run_id IS DISTINCT FROM OLD.paper_run_id
               OR NEW.strategy_version_id IS DISTINCT FROM OLD.strategy_version_id
               OR NEW.mint IS DISTINCT FROM OLD.mint
               OR NEW.opened_at IS DISTINCT FROM OLD.opened_at
               OR NEW.initial_quantity IS DISTINCT FROM OLD.initial_quantity
               OR NEW.total_cost_basis_sol IS DISTINCT FROM OLD.total_cost_basis_sol
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'paper position opening identity is immutable';
            END IF;
            IF NEW.remaining_quantity > OLD.remaining_quantity
               OR NEW.peak_price_sol_per_token < OLD.peak_price_sol_per_token
               OR NEW.completed_take_profit_steps < OLD.completed_take_profit_steps
               OR NEW.last_quote_observed_at < OLD.last_quote_observed_at
               OR (NEW.last_quote_observed_at = OLD.last_quote_observed_at
                   AND NEW.last_source_event_id IS NOT NULL
                   AND OLD.last_source_event_id IS NOT NULL
                   AND NEW.last_source_event_id <= OLD.last_source_event_id)
               OR (OLD.last_source_event_id IS NOT NULL
                   AND NEW.last_source_event_id IS NULL)
               OR (OLD.trailing_armed_at IS NOT NULL
                   AND NEW.trailing_armed_at IS DISTINCT FROM OLD.trailing_armed_at)
               OR NEW.updated_at < OLD.updated_at THEN
                RAISE EXCEPTION 'paper position progress cannot move backward';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_paper_positions_projection_guard
        BEFORE UPDATE OR DELETE ON paper_positions
        FOR EACH ROW EXECUTE FUNCTION protect_paper_position_projection()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_paper_positions_projection_guard ON paper_positions")
    op.execute("DROP FUNCTION protect_paper_position_projection()")
    for table in reversed(
        (
            "strategies",
            "paper_runs",
            "paper_accounts",
            "paper_orders",
            "paper_fills",
            "paper_fill_costs",
            "paper_cash_ledger_entries",
            "paper_equity_snapshots",
            "paper_position_exposure_snapshots",
        )
    ):
        op.execute(f"DROP TRIGGER trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION reject_paper_immutable_mutation()")
    op.execute("DROP TRIGGER trg_strategy_versions_immutable ON strategy_versions")
    op.execute("DROP FUNCTION protect_strategy_version()")

    op.drop_table("paper_position_exposure_snapshots")
    op.drop_index(
        "ix_paper_equity_snapshots_run_observed",
        table_name="paper_equity_snapshots",
    )
    op.drop_table("paper_equity_snapshots")
    op.drop_index(
        "ix_paper_cash_ledger_entries_account_occurred",
        table_name="paper_cash_ledger_entries",
    )
    op.drop_table("paper_cash_ledger_entries")
    op.drop_table("paper_fill_costs")
    op.drop_index("ix_paper_fills_run_occurred", table_name="paper_fills")
    op.drop_table("paper_fills")
    op.drop_index("ix_paper_orders_run_submitted", table_name="paper_orders")
    op.drop_table("paper_orders")
    op.drop_index("uq_paper_positions_open_run_mint", table_name="paper_positions")
    op.drop_index("ix_paper_positions_run_status", table_name="paper_positions")
    op.drop_table("paper_positions")
    op.drop_table("paper_accounts")
    op.drop_index("ix_paper_runs_strategy_created", table_name="paper_runs")
    op.drop_table("paper_runs")
    op.drop_index(
        "ix_strategy_versions_strategy_created",
        table_name="strategy_versions",
    )
    op.drop_index("ix_strategy_versions_fingerprint", table_name="strategy_versions")
    op.drop_table("strategy_versions")
    op.drop_table("strategies")
