"""Add wallet_lineage (funding-graph capture, Wallet_Graph_Plan Phase B)

Revision ID: 8d21c04e9ab3
Revises: 5c3e9a1b7f02
Create Date: 2026-07-14
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "8d21c04e9ab3"
down_revision: Union[str, Sequence[str], None] = "5c3e9a1b7f02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wallet_lineage",
        sa.Column("wallet", sa.Text(), primary_key=True),
        sa.Column("funded_by", sa.Text(), nullable=True),
        sa.Column("funded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tx_signature", sa.Text(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="1"),
        # resolved | cex | deep | unresolved | error
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_wallet_lineage_funded_by", "wallet_lineage", ["funded_by"])


def downgrade() -> None:
    op.drop_index("ix_wallet_lineage_funded_by")
    op.drop_table("wallet_lineage")
