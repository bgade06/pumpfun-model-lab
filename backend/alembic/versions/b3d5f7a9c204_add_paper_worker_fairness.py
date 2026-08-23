"""Add fair scheduling state for paper-run worker claims.

Revision ID: b3d5f7a9c204
Revises: a2c4e6f8b103
Create Date: 2026-08-22
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "b3d5f7a9c204"
down_revision: Union[str, Sequence[str], None] = "a2c4e6f8b103"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_paper_runs_claim", table_name="paper_runs")
    op.add_column(
        "paper_runs",
        sa.Column("last_processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_paper_runs_claim",
        "paper_runs",
        ["status", "lease_expires_at", "last_processed_at", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_paper_runs_claim", table_name="paper_runs")
    op.drop_column("paper_runs", "last_processed_at")
    op.create_index(
        "ix_paper_runs_claim",
        "paper_runs",
        ["status", "lease_expires_at", "created_at"],
    )
