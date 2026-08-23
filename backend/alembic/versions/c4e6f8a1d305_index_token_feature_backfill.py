"""Index token observation time for bounded feature backfills.

Revision ID: c4e6f8a1d305
Revises: b3d5f7a9c204
Create Date: 2026-08-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4e6f8a1d305"
down_revision: str | None = "b3d5f7a9c204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_tokens_first_seen_at", "tokens", ["first_seen_at"])


def downgrade() -> None:
    op.drop_index("ix_tokens_first_seen_at", table_name="tokens")
