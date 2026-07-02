"""Database retention so the trade firehose does not grow without bound.

Raw trade events are only needed transiently: features are computed in a token's
first minutes, labels come from migration events, and trader scoring uses a recent
window. Older trade rows can be deleted to keep the database small enough for a
modest always-on host. Launches and migrations are kept (low volume, structural).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType

logger = logging.getLogger(__name__)


async def prune_old_trade_events(
    session: AsyncSession, retention_days: int, now: Optional[datetime] = None
) -> int:
    """Delete trade events older than the retention window. Returns rows deleted."""
    if retention_days <= 0:
        return 0
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(days=retention_days)
    result = await session.execute(
        delete(TokenEvent).where(
            TokenEvent.event_type.in_(
                (EventType.TRADE.value, EventType.PRICE_SNAPSHOT.value)
            ),
            TokenEvent.received_at < cutoff,
        )
    )
    await session.commit()
    deleted = result.rowcount or 0
    if deleted:
        logger.info("pruned %d trade events older than %d days", deleted, retention_days)
    return deleted


async def run_maintenance_scheduler(
    database: Database, retention_days: int, interval_seconds: float = 21600
) -> None:
    if retention_days <= 0:
        return
    while True:
        try:
            async with database.sessions() as session:
                await prune_old_trade_events(session, retention_days)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("maintenance prune failed")
        await asyncio.sleep(interval_seconds)
