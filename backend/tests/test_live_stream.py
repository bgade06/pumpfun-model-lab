"""Live-stream contract, backpressure, and WebSocket behavior without a Redis server."""

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pumpfun_intelligence.api.stream_routes import (
    CLOSE_STREAM_DISABLED,
    CLOSE_UNAUTHENTICATED,
    router,
)
from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType, NormalizedEvent, TradeSide, event_fingerprint
from pumpfun_intelligence.streaming.hub import LiveEventHub, create_hub
from pumpfun_intelligence.streaming.messages import (
    LIVE_EVENT_CHANNEL,
    LIVE_EVENT_SCHEMA,
    StreamFilter,
    live_event_message,
    live_event_payload,
)
from pumpfun_intelligence.streaming.publisher import (
    PUBLISH_BATCH_SIZE,
    LiveEventPublisher,
    create_publisher,
)

RECEIVED_AT = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)


def trade(index: int = 0, *, mint: str = "MintA") -> NormalizedEvent:
    return NormalizedEvent(
        event_type=EventType.TRADE,
        source="solana_rpc",
        received_at=RECEIVED_AT,
        mint=mint,
        wallet=f"wallet-{index}",
        side=TradeSide.BUY,
        sol_amount=Decimal("0.100000000000000001"),
        token_amount=Decimal("1500.5"),
        market_cap_sol=Decimal("31.25"),
        tx_signature=f"signature-{index}",
        slot=1000 + index,
        raw_payload={"provider": "detail that must not be streamed"},
    )


def launch(mint: str = "MintA") -> NormalizedEvent:
    return NormalizedEvent(
        event_type=EventType.NEW_TOKEN,
        source="pumpportal",
        received_at=RECEIVED_AT,
        mint=mint,
        name="Token",
        symbol="TKN",
    )


class FakePipeline:
    def __init__(self, client: "FakeRedis") -> None:
        self.client = client
        self.commands: list[tuple[str, str]] = []

    def publish(self, channel: str, message: str) -> None:
        self.commands.append((channel, message))

    async def execute(self) -> None:
        if self.client.fail:
            raise ConnectionError("redis unavailable")
        self.client.published.extend(self.commands)


class FakePubSub:
    def __init__(self, client: "FakeRedis") -> None:
        self.client = client
        self.closed = False
        self.script: list[Any] = []

    async def subscribe(self, channel: str) -> None:
        self.client.subscribed.append(channel)
        self.script = self.client.scripts.pop(0) if self.client.scripts else []

    async def get_message(self, ignore_subscribe_messages: bool = False, timeout: float = 0):
        if not self.script:
            # An idle channel yields None after the poll timeout; it never raises.
            await asyncio.sleep(0.005)
            return None
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return {"type": "message", "data": item}

    async def aclose(self) -> None:
        self.closed = True


class FakeRedis:
    def __init__(self) -> None:
        self.fail = False
        self.published: list[tuple[str, str]] = []
        self.subscribed: list[str] = []
        self.scripts: list[list[Any]] = []

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self)

    def pubsub(self) -> FakePubSub:
        return FakePubSub(self)

    async def aclose(self) -> None:
        return None


def test_message_contract_is_compact_lossless_and_identifiable() -> None:
    event = trade()

    payload = live_event_payload(event)

    assert payload["schema_version"] == LIVE_EVENT_SCHEMA
    assert payload["fingerprint"] == event_fingerprint(event)
    assert payload["event_type"] == "trade"
    assert payload["side"] == "buy"
    # Decimal precision survives the wire as text rather than a rounded float.
    assert payload["sol_amount"] == "0.100000000000000001"
    assert payload["received_at"] == RECEIVED_AT.isoformat()
    assert "raw_payload" not in payload
    assert json.loads(live_event_message(event)) == payload


def test_filter_restricts_by_event_type_and_mint() -> None:
    trade_payload = live_event_payload(trade(mint="MintA"))
    launch_payload = live_event_payload(launch(mint="MintB"))

    assert StreamFilter().matches(trade_payload)
    assert StreamFilter(event_types=frozenset({"trade"})).matches(trade_payload)
    assert not StreamFilter(event_types=frozenset({"trade"})).matches(launch_payload)
    assert StreamFilter(mint="MintB").matches(launch_payload)
    assert not StreamFilter(event_types=frozenset({"new_token"}), mint="MintA").matches(
        launch_payload
    )


def test_stream_is_disabled_without_a_redis_url() -> None:
    assert create_publisher(Settings(_env_file=None)) is None
    assert create_hub(Settings(_env_file=None)) is None


@pytest.mark.parametrize("url", ["not-a-url", "http://redis:6379", "redis://redis:notaport/0"])
def test_a_misconfigured_redis_url_disables_the_stream_instead_of_failing_startup(url: str) -> None:
    settings = Settings(_env_file=None, redis_url=url)

    assert create_publisher(settings) is None
    assert create_hub(settings) is None


async def test_publisher_pipelines_committed_events_in_order() -> None:
    client = FakeRedis()
    publisher = LiveEventPublisher(client)

    publisher.offer([trade(0), trade(1), launch()])
    sent = await publisher.flush_once()

    assert sent == 3
    assert publisher.published == 3
    assert publisher.pending == 0
    assert publisher.connected is True
    assert [channel for channel, _ in client.published] == [LIVE_EVENT_CHANNEL] * 3
    assert [json.loads(message)["event_type"] for _, message in client.published] == [
        "trade",
        "trade",
        "new_token",
    ]


async def test_publisher_buffer_is_bounded_and_evicts_oldest() -> None:
    publisher = LiveEventPublisher(FakeRedis(), max_pending=3)

    publisher.offer([trade(index) for index in range(5)])

    assert publisher.pending == 3
    assert publisher.dropped == 2
    await publisher.flush_once()
    assert publisher.published == 3


def test_offer_never_raises_into_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = LiveEventPublisher(FakeRedis())
    real = live_event_message

    def flaky(event: NormalizedEvent) -> str:
        if event.tx_signature == "signature-1":
            raise ValueError("unserializable")
        return real(event)

    monkeypatch.setattr("pumpfun_intelligence.streaming.publisher.live_event_message", flaky)

    publisher.offer([trade(0), trade(1), trade(2)])

    assert publisher.rejected == 1
    assert publisher.pending == 2
    assert publisher.dropped == 0


async def test_publisher_batches_are_bounded() -> None:
    client = FakeRedis()
    publisher = LiveEventPublisher(client)
    publisher.offer([trade(index) for index in range(PUBLISH_BATCH_SIZE + 5)])

    assert await publisher.flush_once() == PUBLISH_BATCH_SIZE
    assert publisher.pending == 5


async def test_redis_outage_never_raises_into_ingestion_and_recovers() -> None:
    client = FakeRedis()
    client.fail = True
    publisher = LiveEventPublisher(client, retry_min_seconds=0.01, retry_max_seconds=0.02)
    runner = asyncio.create_task(publisher.run())
    try:
        # offer() is synchronous and cannot fail the caller's durable write path.
        publisher.offer([trade(0)])
        for _ in range(200):
            if publisher.errors:
                break
            await asyncio.sleep(0.005)
        assert publisher.errors >= 1
        assert publisher.dropped == 1
        assert publisher.connected is False
        assert "ConnectionError" in (publisher.last_error or "")

        client.fail = False
        publisher.offer([trade(1)])
        for _ in range(200):
            if publisher.published:
                break
            await asyncio.sleep(0.005)
        assert publisher.published == 1
        assert publisher.connected is True
        assert publisher.last_error is None
        assert not runner.done()
    finally:
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner


async def test_hub_fans_out_with_per_client_filters() -> None:
    hub = LiveEventHub(FakeRedis())
    with (
        hub.subscribe(StreamFilter()) as everything,
        hub.subscribe(StreamFilter(event_types=frozenset({"new_token"}))) as launches,
    ):
        assert hub.dispatch(live_event_message(trade())) == 1
        assert hub.dispatch(live_event_message(launch()).encode()) == 2

        assert everything.queue.qsize() == 2
        assert launches.queue.qsize() == 1
        assert json.loads(launches.queue.get_nowait())["event_type"] == "new_token"
        assert hub.snapshot()["clients"] == 2
    assert hub.snapshot()["clients"] == 0
    assert hub.received == 2


async def test_slow_client_loses_only_its_own_oldest_messages() -> None:
    hub = LiveEventHub(FakeRedis(), client_queue_size=2)
    with hub.subscribe(StreamFilter()) as slow, hub.subscribe(StreamFilter()) as other:
        other_seen = []
        for index in range(4):
            hub.dispatch(live_event_message(trade(index)))
            other_seen.append(json.loads(other.queue.get_nowait())["tx_signature"])

        assert other_seen == [f"signature-{index}" for index in range(4)]
        assert other.dropped == 0
        assert slow.dropped == 2
        assert [json.loads(slow.queue.get_nowait())["tx_signature"] for _ in range(2)] == [
            "signature-2",
            "signature-3",
        ]


async def test_hub_counts_malformed_messages_without_delivering() -> None:
    hub = LiveEventHub(FakeRedis())
    with hub.subscribe(StreamFilter()) as subscription:
        assert hub.dispatch("not json") == 0
        assert hub.dispatch("[1, 2]") == 0
        assert subscription.queue.empty()
    assert hub.malformed == 2
    assert hub.received == 0


async def test_hub_resubscribes_after_the_redis_connection_drops() -> None:
    client = FakeRedis()
    client.scripts = [
        [live_event_message(trade(0)), ConnectionError("connection reset")],
        [live_event_message(trade(1))],
    ]
    hub = LiveEventHub(client, retry_min_seconds=0.01, retry_max_seconds=0.02)
    with hub.subscribe(StreamFilter()) as subscription:
        runner = asyncio.create_task(hub.run())
        try:
            first = json.loads(await asyncio.wait_for(subscription.queue.get(), 2))
            second = json.loads(await asyncio.wait_for(subscription.queue.get(), 2))
        finally:
            runner.cancel()
            with pytest.raises(asyncio.CancelledError):
                await runner

    assert [first["tx_signature"], second["tx_signature"]] == ["signature-0", "signature-1"]
    assert client.subscribed == [LIVE_EVENT_CHANNEL, LIVE_EVENT_CHANNEL]
    assert hub.reconnects >= 1


async def test_hub_stays_subscribed_while_the_channel_is_idle() -> None:
    client = FakeRedis()
    hub = LiveEventHub(client, retry_min_seconds=0.01, poll_seconds=0.01)
    runner = asyncio.create_task(hub.run())
    try:
        await asyncio.sleep(0.15)
        assert hub.connected is True
        assert hub.reconnects == 0
        assert client.subscribed == [LIVE_EVENT_CHANNEL]
    finally:
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner


def stream_app(*, hub: LiveEventHub | None, auth_required: bool = False) -> FastAPI:
    app = FastAPI()
    settings = Settings(_env_file=None, auth_required=auth_required)
    app.state.settings = settings
    # The engine is lazy; the unauthenticated development path never connects.
    app.state.database = Database(settings)
    app.state.live_hub = hub
    app.include_router(router)

    @app.post("/__emit")
    async def emit(payload: dict[str, Any]) -> dict[str, int]:
        # Dispatch on the server loop, exactly as the Redis listener does.
        assert hub is not None
        return {"delivered": hub.dispatch(json.dumps(payload))}

    return app


def test_websocket_streams_only_events_matching_the_subscription() -> None:
    hub = LiveEventHub(FakeRedis())
    with TestClient(stream_app(hub=hub)) as client:
        with client.websocket_connect("/api/v1/stream/events?event_type=trade&mint=MintA") as ws:
            assert ws.receive_json() == {
                "type": "subscribed",
                "schema_version": LIVE_EVENT_SCHEMA,
                "filter": {"event_types": ["trade"], "mint": "MintA"},
            }
            assert client.post("/__emit", json=live_event_payload(launch())).json() == {
                "delivered": 0
            }
            assert client.post(
                "/__emit", json=live_event_payload(trade(0, mint="MintB"))
            ).json() == {"delivered": 0}
            assert client.post("/__emit", json=live_event_payload(trade(7))).json() == {
                "delivered": 1
            }

            received = ws.receive_json()

        assert received["tx_signature"] == "signature-7"
        assert received["schema_version"] == LIVE_EVENT_SCHEMA
        status = client.get("/api/v1/stream/status").json()
        assert status["enabled"] is True
        assert status["received"] == 3


def test_websocket_releases_its_subscription_on_disconnect() -> None:
    hub = LiveEventHub(FakeRedis())
    with TestClient(stream_app(hub=hub)) as client:
        with client.websocket_connect("/api/v1/stream/events") as ws:
            ws.receive_json()
            assert client.get("/api/v1/stream/status").json()["clients"] == 1
        for _ in range(100):
            if client.get("/api/v1/stream/status").json()["clients"] == 0:
                break
        assert client.get("/api/v1/stream/status").json()["clients"] == 0


def _close_code(client: TestClient, url: str) -> int:
    with client.websocket_connect(url) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    return closed.value.code


def test_websocket_refuses_unknown_event_types() -> None:
    with TestClient(stream_app(hub=LiveEventHub(FakeRedis()))) as client:
        assert _close_code(client, "/api/v1/stream/events?event_type=wallet_dump") == 1008


def test_websocket_reports_a_disabled_stream() -> None:
    with TestClient(stream_app(hub=None)) as client:
        assert _close_code(client, "/api/v1/stream/events") == CLOSE_STREAM_DISABLED
        assert client.get("/api/v1/stream/status").json() == {
            "schema_version": "live_stream_status_v1",
            "enabled": False,
        }


def test_websocket_requires_an_api_key_when_authentication_is_enabled() -> None:
    hub = LiveEventHub(FakeRedis())
    with TestClient(stream_app(hub=hub, auth_required=True)) as client:
        assert _close_code(client, "/api/v1/stream/events") == CLOSE_UNAUTHENTICATED
    assert hub.snapshot()["clients"] == 0
