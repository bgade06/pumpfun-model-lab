"""Read-only operational health and cross-provider idempotency audits."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import ServiceHeartbeat, TokenEvent
from pumpfun_intelligence.operations.schemas import (
    CrossProviderAnomalyResponse,
    OperationsStatusResponse,
    ServiceHeartbeatResponse,
)


class OperationsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def status(self, *, stale_after: timedelta) -> OperationsStatusResponse:
        now = datetime.now(timezone.utc)
        rows = list(
            (
                await self.session.scalars(
                    select(ServiceHeartbeat).order_by(
                        ServiceHeartbeat.role,
                        ServiceHeartbeat.instance_id,
                    )
                )
            ).all()
        )
        heartbeats = [
            ServiceHeartbeatResponse(
                role=row.role,
                instance_id=row.instance_id,
                status=row.status,
                started_at=row.started_at,
                last_seen_at=row.last_seen_at,
                stale=row.last_seen_at < now - stale_after,
                details=row.details,
            )
            for row in rows
        ]
        anomalies = await self._cross_provider_anomalies()
        required_roles = {"api", "worker", "ingestion"}
        fresh_roles = {
            item.role for item in heartbeats if not item.stale and item.status == "healthy"
        }
        return OperationsStatusResponse(
            healthy=required_roles <= fresh_roles,
            generated_at=now,
            heartbeats=heartbeats,
            cross_provider_anomalies=anomalies,
        )

    async def _cross_provider_anomalies(self) -> list[CrossProviderAnomalyResponse]:
        provider_count = func.count(distinct(TokenEvent.source))
        fingerprint_count = func.count(distinct(TokenEvent.event_fingerprint))
        rows = (
            await self.session.execute(
                select(
                    TokenEvent.tx_signature,
                    TokenEvent.mint,
                    TokenEvent.event_type,
                    provider_count.label("provider_count"),
                    fingerprint_count.label("fingerprint_count"),
                    func.array_agg(distinct(TokenEvent.source)).label("sources"),
                )
                .where(TokenEvent.tx_signature.is_not(None))
                .group_by(
                    TokenEvent.tx_signature,
                    TokenEvent.mint,
                    TokenEvent.event_type,
                )
                .having(provider_count > 1, fingerprint_count > 1)
                .order_by(TokenEvent.tx_signature)
                .limit(100)
            )
        ).all()
        return [
            CrossProviderAnomalyResponse(
                tx_signature=row.tx_signature,
                mint=row.mint,
                event_type=row.event_type,
                provider_count=int(row.provider_count),
                fingerprint_count=int(row.fingerprint_count),
                sources=sorted(row.sources),
            )
            for row in rows
        ]
