"""Publisher-to-hub round trip against a real Redis server."""

import asyncio
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from pumpfun_intelligence.events import EventType, NormalizedEvent, TradeSide
from pumpfun_intelligence.streaming.hub import LiveEventHub
from pumpfun_intelligence.streaming.messages import StreamFilter
from pumpfun_intelligence.streaming.publisher import LiveEventPublisher

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not TEST_REDIS_URL, reason="TEST_REDIS_URL is not set")


def _client(socket_timeout: float = 5):
    from redis.asyncio import Redis

    return Redis.from_url(TEST_REDIS_URL, decode_responses=True, socket_timeout=socket_timeout)


def _trade(index: int) -> NormalizedEvent:
    return NormalizedEvent(
        event_type=EventType.TRADE,
        source="solana_rpc",
        received_at=datetime.now(timezone.utc),
        mint="IntegrationMint",
        wallet="wallet",
        side=TradeSide.SELL,
        sol_amount=Decimal("0.25"),
        tx_signature=f"integration-{index}",
    )


async def test_events_published_by_ingestion_reach_filtered_hub_clients() -> None:
    channel = f"pumpfun:test:{uuid4().hex}"
    publisher = LiveEventPublisher(_client(), channel=channel)
    hub = LiveEventHub(_client(), channel=channel)
    hub_task = asyncio.create_task(hub.run())
    publisher_task = asyncio.create_task(publisher.run())
    try:
        for _ in range(200):
            if hub.connected:
                break
            await asyncio.sleep(0.01)
        assert hub.connected
        # SUBSCRIBE is acknowledged asynchronously; give Redis one round trip.
        await asyncio.sleep(0.1)

        with (
            hub.subscribe(StreamFilter(event_types=frozenset({"trade"}))) as trades,
            hub.subscribe(StreamFilter(event_types=frozenset({"migration"}))) as migrations,
        ):
            publisher.offer([_trade(index) for index in range(25)])
            received = [
                json.loads(await asyncio.wait_for(trades.queue.get(), 5)) for _ in range(25)
            ]

            assert [item["tx_signature"] for item in received] == [
                f"integration-{index}" for index in range(25)
            ]
            assert received[0]["sol_amount"] == "0.25"
            assert migrations.queue.empty()
        # Subscribers can observe a batch before the publisher's awaited
        # execute() returns and its counter is updated, so wait for the counter.
        for _ in range(200):
            if publisher.published == 25:
                break
            await asyncio.sleep(0.01)
        assert publisher.published == 25
        assert publisher.dropped == 0
    finally:
        for task in (hub_task, publisher_task):
            task.cancel()
        for task in (hub_task, publisher_task):
            with pytest.raises(asyncio.CancelledError):
                await task
        await publisher.close()
        await hub.close()


async def test_idle_channel_outlasting_the_socket_timeout_does_not_drop_the_subscription() -> None:
    # Regression: a blocking read raised the socket timeout on a quiet feed, so the
    # hub resubscribed every few seconds and lost messages published in the gap.
    channel = f"pumpfun:test:{uuid4().hex}"
    publisher = LiveEventPublisher(_client(), channel=channel)
    hub = LiveEventHub(_client(socket_timeout=0.5), channel=channel, poll_seconds=0.2)
    hub_task = asyncio.create_task(hub.run())
    try:
        for _ in range(200):
            if hub.connected:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(1.5)
        assert hub.reconnects == 0
        assert hub.last_error is None

        with hub.subscribe(StreamFilter()) as subscription:
            publisher.offer([_trade(1)])
            await publisher.flush_once()
            received = json.loads(await asyncio.wait_for(subscription.queue.get(), 5))
        assert received["tx_signature"] == "integration-1"
    finally:
        hub_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await hub_task
        await publisher.close()
        await hub.close()
