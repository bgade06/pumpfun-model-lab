"""API-side fan-out: one Redis subscription per process, many WebSocket clients."""

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Union

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.streaming.messages import LIVE_EVENT_CHANNEL, StreamFilter
from pumpfun_intelligence.streaming.publisher import create_redis_client

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Subscription:
    filter: StreamFilter
    queue: "asyncio.Queue[str]"
    delivered: int = 0
    dropped: int = 0
    subscribed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class LiveEventHub:
    """Deliver Redis pub/sub messages to per-client bounded queues.

    A slow WebSocket client only loses its own oldest messages; it cannot
    apply backpressure to Redis, to other clients, or to ingestion.
    """

    def __init__(
        self,
        client: Any,
        *,
        channel: str = LIVE_EVENT_CHANNEL,
        client_queue_size: int = 500,
        retry_min_seconds: float = 0.5,
        retry_max_seconds: float = 15.0,
        poll_seconds: float = 1.0,
    ) -> None:
        self._client = client
        self.channel = channel
        self._client_queue_size = client_queue_size
        self._poll_seconds = poll_seconds
        self._retry_min = retry_min_seconds
        self._retry_max = retry_max_seconds
        self._subscriptions: set[Subscription] = set()
        self.connected = False
        self.received = 0
        self.malformed = 0
        self.reconnects = 0
        self.last_error: Optional[str] = None
        self.last_message_at: Optional[datetime] = None

    @contextmanager
    def subscribe(self, stream_filter: StreamFilter) -> Iterator[Subscription]:
        subscription = Subscription(
            filter=stream_filter,
            queue=asyncio.Queue(maxsize=self._client_queue_size),
        )
        self._subscriptions.add(subscription)
        try:
            yield subscription
        finally:
            self._subscriptions.discard(subscription)

    def dispatch(self, raw: Union[str, bytes]) -> int:
        """Route one channel message to matching clients; returns deliveries."""

        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            self.malformed += 1
            return 0
        self.received += 1
        self.last_message_at = datetime.now(timezone.utc)
        delivered = 0
        for subscription in self._subscriptions:
            if not subscription.filter.matches(payload):
                continue
            if subscription.queue.full():
                # Prefer fresh market state over a stale backlog.
                with suppress(asyncio.QueueEmpty):
                    subscription.queue.get_nowait()
                subscription.dropped += 1
            subscription.queue.put_nowait(text)
            subscription.delivered += 1
            delivered += 1
        return delivered

    async def run(self) -> None:
        delay = self._retry_min
        while True:
            pubsub = self._client.pubsub()
            try:
                await pubsub.subscribe(self.channel)
                self.connected = True
                self.last_error = None
                delay = self._retry_min
                while True:
                    # A bounded poll, not a blocking read: an idle channel returns
                    # None instead of raising the client's socket timeout, and each
                    # call lets the client run its connection health check.
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=self._poll_seconds,
                    )
                    if message is not None and message.get("type") == "message":
                        self.dispatch(message["data"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("live event subscription lost; retrying in %.1fs: %s", delay, exc)
            finally:
                self.connected = False
                with suppress(Exception):
                    await pubsub.aclose()
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._retry_max)

    def snapshot(self) -> dict[str, object]:
        return {
            "enabled": True,
            "connected": self.connected,
            "channel": self.channel,
            "clients": len(self._subscriptions),
            "received": self.received,
            "malformed": self.malformed,
            "client_dropped": sum(item.dropped for item in self._subscriptions),
            "reconnects": self.reconnects,
            "last_error": self.last_error,
            "last_message_at": self.last_message_at,
        }

    async def close(self) -> None:
        await self._client.aclose()


def create_hub(settings: Settings) -> Optional[LiveEventHub]:
    """Return a hub, or ``None`` when the stream is unset or misconfigured.

    A bad ``REDIS_URL`` disables the optional live stream; the API still starts.
    """

    if not settings.redis_url:
        return None
    try:
        client = create_redis_client(settings)
    except Exception:
        logger.exception("live stream disabled: invalid Redis configuration")
        return None
    return LiveEventHub(client, client_queue_size=settings.live_stream_client_queue_size)
