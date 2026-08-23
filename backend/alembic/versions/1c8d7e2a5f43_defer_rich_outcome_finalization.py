"""Reopen rich outcomes finalized before their evidence window matured.

Revision ID: 1c8d7e2a5f43
Revises: e3915f4d61c0
Create Date: 2026-08-21
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "1c8d7e2a5f43"
down_revision: Union[str, Sequence[str], None] = "e3915f4d61c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Earlier code could enrich a migrated token immediately. Reopen only rows
    # whose finalization timestamp proves the six-hour evidence window was incomplete.
    op.execute(
        sa.text(
            """
            UPDATE outcomes AS outcome
            SET label_finalized_at = NULL
            FROM tokens AS token
            WHERE outcome.mint = token.mint
              AND outcome.graduated IS TRUE
              AND outcome.label_finalized_at IS NOT NULL
              AND outcome.label_finalized_at < token.first_seen_at + INTERVAL '6 hours'
            """
        )
    )


def downgrade() -> None:
    # This only reopens derived data; the prior scheduler can safely finalize it again.
    pass
