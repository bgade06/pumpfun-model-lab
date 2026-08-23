"""Persist provider connection intervals needed for negative-label certainty."""

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import IngestionCoverage

PUMPPORTAL_SOURCE = "pumpportal"
PUMPPORTAL_LIFECYCLE_STREAM = "launches_migrations"


class CoverageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(self, *, source: str, stream: str, at: datetime) -> int:
        # A prior open row ended at its last durable heartbeat if the process died.
        await self.session.execute(
            update(IngestionCoverage)
            .where(
                IngestionCoverage.source == source,
                IngestionCoverage.stream == stream,
                IngestionCoverage.disconnected_at.is_(None),
            )
            .values(
                disconnected_at=IngestionCoverage.last_heartbeat_at,
                end_reason="process_restart",
            )
        )
        coverage = IngestionCoverage(
            source=source,
            stream=stream,
            connected_at=at,
            last_heartbeat_at=at,
        )
        self.session.add(coverage)
        await self.session.commit()
        await self.session.refresh(coverage)
        return coverage.id

    async def heartbeat(self, coverage_id: int, *, at: datetime) -> None:
        await self.session.execute(
            update(IngestionCoverage)
            .where(
                IngestionCoverage.id == coverage_id,
                IngestionCoverage.disconnected_at.is_(None),
            )
            .values(last_heartbeat_at=at)
        )
        await self.session.commit()

    async def finish(self, coverage_id: int, *, at: datetime, reason: str) -> None:
        await self.session.execute(
            update(IngestionCoverage)
            .where(
                IngestionCoverage.id == coverage_id,
                IngestionCoverage.disconnected_at.is_(None),
            )
            .values(last_heartbeat_at=at, disconnected_at=at, end_reason=reason)
        )
        await self.session.commit()
