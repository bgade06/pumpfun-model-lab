"""Separate feature schema identity from row completeness.

Revision ID: 31f6a2d4c8b9
Revises: 1c8d7e2a5f43
Create Date: 2026-08-21
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "31f6a2d4c8b9"
down_revision: Union[str, Sequence[str], None] = "1c8d7e2a5f43"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The old name stored row completeness, never a trained-model version.
    op.alter_column(
        "token_features",
        "model_version",
        new_column_name="feature_row_version",
        existing_type=sa.Text(),
        existing_nullable=True,
    )
    op.execute(
        "UPDATE token_features "
        "SET feature_row_version = 'structural_v0' "
        "WHERE feature_row_version IS NULL"
    )
    op.alter_column(
        "token_features",
        "feature_row_version",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.add_column(
        "token_features",
        sa.Column(
            "feature_schema_version",
            sa.Text(),
            server_default="token_features_v1",
            nullable=False,
        ),
    )
    # Existing rows did not retain wall-clock materialization time.
    op.add_column(
        "token_features",
        sa.Column("materialized_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.alter_column(
        "token_features",
        "feature_schema_version",
        existing_type=sa.Text(),
        server_default=None,
    )

    # Fail visibly rather than deleting ambiguous historical duplicates.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1
                    FROM token_features
                    GROUP BY mint, feature_window_seconds, feature_schema_version
                    HAVING COUNT(*) > 1
                ) THEN
                    RAISE EXCEPTION 'duplicate token feature identities require manual review';
                END IF;
            END
            $$
            """
        )
    )
    op.create_unique_constraint(
        "uq_token_features_mint_window_schema",
        "token_features",
        ["mint", "feature_window_seconds", "feature_schema_version"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_token_features_mint_window_schema",
        "token_features",
        type_="unique",
    )
    op.drop_column("token_features", "materialized_at")
    op.drop_column("token_features", "feature_schema_version")
    op.alter_column(
        "token_features",
        "feature_row_version",
        new_column_name="model_version",
        existing_type=sa.Text(),
        existing_nullable=False,
        nullable=True,
    )
