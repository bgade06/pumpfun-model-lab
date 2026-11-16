"""PumpPortal websocket adapter for launches and migrations.

Provider limitation: the public feed can disconnect or duplicate events; repository
idempotency and health reporting are required.
"""

import asyncio
import json
import logging
import random
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any, Optional, Union

from pydantic import ValidationError
from websockets.asyncio.client import connect

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import (
    EventNormalizationError,
    EventType,
    NormalizedEvent,
    normalize_pumpportal_event,
)
from pumpfun_intelligence.ingestion.coverage import (
    PUMPPORTAL_LIFECYCLE_STREAM,
    PUMPPORTAL_SOURCE,
    CoverageRepository,
)
from pumpfun_intelligence.ingestion.health import FeedHealth
from pumpfun_intelligence.streaming.publisher import LiveEventPublisher

logger = logging.getLogger(__name__)


SUBSCRIPTIONS: tuple[dict[str, Any], ...] = (
    {"method": "subscribeNewToken"},
    {"method": "subscribeMigration"},
)


class PumpPortalIngestor:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        health: FeedHealth,
        publisher: Optional[LiveEventPublisher] = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.health = health
        self.publisher = publisher
        self._stopping = asyncio.Event()

    async def run(self) -> None:
        self.health.mark_started()
        delay = self.settings.reconnect_min_seconds
        while not self._stopping.is_set():
            try:
                await self._consume()
                delay = self.settings.reconnect_min_seconds
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.health.mark_disconnected(exc)
                self.health.reconnects += 1
                sleep_for = min(delay, self.settings.reconnect_max_seconds)
                sleep_for += random.uniform(0, sleep_for * 0.2)
                logger.warning("feed disconnected; retrying in %.2fs: %s", sleep_for, exc)
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=sleep_for)
                delay = min(delay * 2, self.settings.reconnect_max_seconds)

    async def stop(self) -> None:
        self._stopping.set()

    async def _consume(self) -> None:
        coverage_id: int | None = None
        heartbeat_task: asyncio.Task[None] | None = None
        async with connect(
            self.settings.pumpportal_feed_url(),
            ping_interval=self.settings.heartbeat_interval_seconds,
            ping_timeout=self.settings.heartbeat_interval_seconds,
            close_timeout=5,
            max_queue=4096,
        ) as websocket:
            for subscription in SUBSCRIPTIONS:
                await websocket.send(json.dumps(subscription))
            connected_at = datetime.now(timezone.utc)
            async with self.database.sessions() as session:
                coverage_id = await CoverageRepository(session).start(
                    source=PUMPPORTAL_SOURCE,
                    stream=PUMPPORTAL_LIFECYCLE_STREAM,
                    at=connected_at,
                )
            heartbeat_task = asyncio.create_task(
                self._heartbeat_coverage(coverage_id),
                name="pumpportal-coverage-heartbeat",
            )
            self.health.mark_connected()
            logger.info("connected to PumpPortal feed")

            try:
                async for raw_message in websocket:
                    if self._stopping.is_set():
                        break
                    event = await self._handle(raw_message)
                    if (
                        event
                        and event.event_type is EventType.NEW_TOKEN
                        and event.mint
                        and self.settings.trade_ingestion_enabled
                    ):
                        await websocket.send(
                            json.dumps({"method": "subscribeTokenTrade", "keys": [event.mint]})
                        )
            finally:
                if heartbeat_task:
                    heartbeat_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await heartbeat_task
                if coverage_id is not None:
                    async with self.database.sessions() as session:
                        await CoverageRepository(session).finish(
                            coverage_id,
                            at=datetime.now(timezone.utc),
                            reason="stopped" if self._stopping.is_set() else "disconnected",
                        )

        self.health.mark_disconnected()

    async def _heartbeat_coverage(self, coverage_id: int) -> None:
        interval = min(self.settings.heartbeat_interval_seconds, 10.0)
        while True:
            await asyncio.sleep(interval)
            async with self.database.sessions() as session:
                await CoverageRepository(session).heartbeat(
                    coverage_id,
                    at=datetime.now(timezone.utc),
                )

    async def _handle(self, raw_message: Union[str, bytes]) -> Optional[NormalizedEvent]:
        self.health.record_received()
        try:
            payload = json.loads(raw_message)
            if not isinstance(payload, dict):
                raise EventNormalizationError("feed message must be an object")
            event = normalize_pumpportal_event(payload)
            async with self.database.sessions() as session:
                await EventRepository(session).add(event)
            self.health.events_stored += 1
            if self.publisher is not None and event.event_type is not EventType.UNKNOWN:
                # Only after the durable commit, so the stream never leads the log.
                self.publisher.offer([event])
            return event
        except (json.JSONDecodeError, EventNormalizationError, ValidationError) as exc:
            self.health.events_rejected += 1
            logger.warning("rejected malformed feed event: %s", exc)
            return None
        except Exception:
            logger.exception("failed to store feed event")
            raise
