"""Allow provisional graduation outcomes to be enriched.

Revision ID: e3915f4d61c0
Revises: 8d21c04e9ab3
Create Date: 2026-08-15
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "e3915f4d61c0"
down_revision: Union[str, Sequence[str], None] = "8d21c04e9ab3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "outcomes",
        "label_finalized_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )

    # Before this migration, EventRepository marked migration-created rows as
    # finalized even though it populated none of the rich labels. Reset only
    # that narrow legacy shape so the scheduler can enrich existing data once.
    op.execute(
        sa.text(
            """
            UPDATE outcomes
            SET label_finalized_at = NULL
            WHERE graduated IS TRUE
              AND graduated_at IS NOT NULL
              AND peak_market_cap_sol IS NULL
              AND peak_time IS NULL
              AND rugged IS NULL
              AND dev_sold_early IS NULL
              AND max_drawdown IS NULL
              AND return_2x IS NULL
              AND return_5x IS NULL
              AND return_10x IS NULL
            """
        )
    )


def downgrade() -> None:
    # A migration may have recorded a provisional row between upgrade and
    # downgrade. Give it a safe timestamp before restoring the old constraint.
    op.execute(
        sa.text(
            """
            UPDATE outcomes
            SET label_finalized_at = COALESCE(
                label_finalized_at,
                graduated_at,
                CURRENT_TIMESTAMP
            )
            WHERE label_finalized_at IS NULL
            """
        )
    )
    op.alter_column(
        "outcomes",
        "label_finalized_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
