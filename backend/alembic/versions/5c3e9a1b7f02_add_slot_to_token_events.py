"""Add slot to token_events (bundle-signature capture)

Revision ID: 5c3e9a1b7f02
Revises: 27b43b4df6d2
Create Date: 2026-07-14
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "5c3e9a1b7f02"
down_revision: Union[str, Sequence[str], None] = "27b43b4df6d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("token_events", sa.Column("slot", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("token_events", "slot")
