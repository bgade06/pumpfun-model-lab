"""Add durable service-role heartbeat records.

Revision ID: a2c4e6f8b103
Revises: f9b2d4e6a801
Create Date: 2026-08-22
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a2c4e6f8b103"
down_revision: Union[str, Sequence[str], None] = "f9b2d4e6a801"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "service_heartbeats",
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.Column("instance_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "status IN ('healthy', 'degraded')",
            name="service_heartbeats_status",
        ),
        sa.PrimaryKeyConstraint(
            "role",
            "instance_id",
            name="pk_service_heartbeats",
        ),
    )
    op.create_index(
        "ix_service_heartbeats_role_seen",
        "service_heartbeats",
        ["role", "last_seen_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_service_heartbeats_role_seen",
        table_name="service_heartbeats",
    )
    op.drop_table("service_heartbeats")
