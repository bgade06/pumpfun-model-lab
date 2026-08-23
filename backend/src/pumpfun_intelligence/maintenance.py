"""Block destructive raw-event retention until archive and restore exist."""

from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession


class RawEventArchiveRequiredError(RuntimeError):
    """Raised when pruning is requested without a recoverable archive."""


async def prune_old_trade_events(
    session: AsyncSession, retention_days: int, now: Optional[datetime] = None
) -> int:
    """Return zero when disabled and reject every destructive request."""
    if retention_days != 0:
        raise RawEventArchiveRequiredError(
            "raw-event pruning requires an implemented and tested archive/restore path"
        )
    return 0
