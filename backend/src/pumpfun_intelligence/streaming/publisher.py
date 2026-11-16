"""Ingestion-side Redis publisher that can never stall or fail the durable write path."""

import asyncio
import logging
from collections import deque
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any, Optional

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.events import NormalizedEvent
from pumpfun_intelligence.streaming.messages import LIVE_EVENT_CHANNEL, live_event_message

logger = logging.getLogger(__name__)

PUBLISH_BATCH_SIZE = 200


class LiveEventPublisher:
    """Publish already-committed events to Redis pub/sub from a bounded buffer.

    Ingestors call the synchronous ``offer`` after their PostgreSQL commit. A
    background task drains the buffer, so a slow or unavailable Redis costs
    live messages (counted in ``dropped``) but never ingestion throughput or
    durable evidence.
    """

    def __init__(
        self,
        client: Any,
        *,
        channel: str = LIVE_EVENT_CHANNEL,
        max_pending: int = 5000,
        retry_min_seconds: float = 0.5,
        retry_max_seconds: float = 15.0,
    ) -> None:
        self._client = client
        self.channel = channel
        self._max_pending = max_pending
        self._retry_min = retry_min_seconds
        self._retry_max = retry_max_seconds
        self._pending: deque[str] = deque()
        self._wake = asyncio.Event()
        self.connected = False
        self.published = 0
        self.dropped = 0
        self.rejected = 0
        self.errors = 0
        self.last_error: Optional[str] = None
        self.last_published_at: Optional[datetime] = None

    @property
    def pending(self) -> int:
        return len(self._pending)

    def offer(self, events: Iterable[NormalizedEvent]) -> None:
        """Queue events without awaiting; evict the oldest message when full.

        Called by ingestors after their PostgreSQL commit. It performs no I/O
        and never raises, so the live stream cannot fail the durable write path.
        """

        for event in events:
            try:
                message = live_event_message(event)
            except Exception:
                # The event is already durable; only its live copy is skipped.
                self.rejected += 1
                logger.exception("live event could not be serialized")
                continue
            if len(self._pending) >= self._max_pending:
                self._pending.popleft()
                self.dropped += 1
            self._pending.append(message)
        if self._pending:
            self._wake.set()

    async def run(self) -> None:
        """Drain the buffer forever; the ingestion leader owns this task.

        Every publish failure is handled here with a capped backoff, so the
        task ends only when the leader cancels it at shutdown.
        """

        delay = self._retry_min
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._pending:
                try:
                    await self.flush_once()
                    delay = self._retry_min
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.connected = False
                    self.errors += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning("live event publish failed; retrying in %.1fs: %s", delay, exc)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, self._retry_max)

    async def flush_once(self) -> int:
        """Publish one pipelined batch; a failed batch is dropped, not retried.

        Retrying would delay newer events behind stale ones. Subscribers that
        need completeness read the PostgreSQL-backed HTTP API instead.
        """

        batch = [
            self._pending.popleft() for _ in range(min(PUBLISH_BATCH_SIZE, len(self._pending)))
        ]
        if not batch:
            return 0
        try:
            pipeline = self._client.pipeline(transaction=False)
            for message in batch:
                pipeline.publish(self.channel, message)
            await pipeline.execute()
        except BaseException:
            # The batch has already left the buffer, so count it as lost whether
            # the cause is a Redis error (run() backs off and continues) or task
            # cancellation at shutdown. Always re-raised, never swallowed.
            self.dropped += len(batch)
            raise
        self.connected = True
        self.published += len(batch)
        self.last_error = None
        self.last_published_at = datetime.now(timezone.utc)
        return len(batch)

    def snapshot(self) -> dict[str, object]:
        return {
            "enabled": True,
            "connected": self.connected,
            "channel": self.channel,
            "published": self.published,
            "dropped": self.dropped,
            "rejected": self.rejected,
            "pending": self.pending,
            "errors": self.errors,
            "last_error": self.last_error,
            "last_published_at": self.last_published_at,
        }

    async def close(self) -> None:
        await self._client.aclose()


def create_redis_client(settings: Settings) -> Any:
    """Build the shared asyncio Redis client with bounded network waits."""

    from redis.asyncio import Redis

    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=5,
        health_check_interval=15,
    )


def create_publisher(settings: Settings) -> Optional[LiveEventPublisher]:
    """Return a publisher, or ``None`` when the stream is unset or misconfigured.

    A bad ``REDIS_URL`` disables the optional live stream; it must not stop the
    ingestion leader from starting.
    """

    if not settings.redis_url:
        return None
    try:
        client = create_redis_client(settings)
    except Exception:
        logger.exception("live stream disabled: invalid Redis configuration")
        return None
    return LiveEventPublisher(client, max_pending=settings.live_stream_publish_buffer)
