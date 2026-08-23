"""Durable service heartbeats used by operational readiness views."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.dialects.postgresql import insert

from pumpfun_intelligence.db.models import ServiceHeartbeat
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.experiments.fingerprint import canonicalize

logger = logging.getLogger(__name__)


async def record_heartbeat(
    database: Database,
    *,
    role: str,
    instance_id: str,
    status: str = "healthy",
    details: dict[str, Any] | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    async with database.sessions() as session:
        await session.execute(
            insert(ServiceHeartbeat)
            .values(
                role=role,
                instance_id=instance_id,
                status=status,
                started_at=now,
                last_seen_at=now,
                details=canonicalize(details or {}),
            )
            .on_conflict_do_update(
                index_elements=[ServiceHeartbeat.role, ServiceHeartbeat.instance_id],
                set_={
                    "status": status,
                    "last_seen_at": now,
                    "details": canonicalize(details or {}),
                },
            )
        )
        await session.commit()


async def run_heartbeat(
    database: Database,
    *,
    role: str,
    instance_id: str,
    interval_seconds: float,
    details: Callable[[], dict[str, Any]] | None = None,
) -> None:
    while True:
        try:
            await record_heartbeat(
                database,
                role=role,
                instance_id=instance_id,
                details=details() if details else {},
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("service heartbeat failed", extra={"role": role})
        await asyncio.sleep(interval_seconds)
