"""Solana RPC websocket adapter and Pump.fun trade-event decoder.

Provider limitation: public RPC endpoints are rate-limited and may omit history;
health, reconnect, watermark, and rebuild policies are correctness requirements.
"""

import asyncio
import base64
import hashlib
import json
import logging
import random
import struct
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional, Union

from sqlalchemy import select
from websockets.asyncio.client import connect

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperPosition, Token
from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType, NormalizedEvent, TradeSide
from pumpfun_intelligence.ingestion.health import FeedHealth
from pumpfun_intelligence.streaming.publisher import LiveEventPublisher

logger = logging.getLogger(__name__)

PUMP_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
# Anchor event discriminator = sha256("event:TradeEvent")[:8]; verified on-chain.
TRADE_EVENT_DISCRIMINATOR = hashlib.sha256(b"event:TradeEvent").digest()[:8]

LAMPORTS_PER_SOL = Decimal(1_000_000_000)
TOKEN_UNITS = Decimal(1_000_000)  # pump.fun tokens use 6 decimals
# Tokens available on the bonding curve at launch (793.1M * 1e6); curve completes
# (graduates) as this is bought down to zero.
INITIAL_REAL_TOKEN_RESERVES = Decimal(793_100_000_000_000)

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

# Trades arrive as a firehose; buffer and flush in batches instead of one commit
# per event. A small batch bounds both DB load and data loss on an unclean exit.
TRADE_BATCH_SIZE = 100
TRADE_FLUSH_INTERVAL_SECONDS = 2.0

# Selective streaming: how often to reconcile subscriptions, and how many new
# subscribes to send per cycle (stays well under free-tier RPC rate limits).
RECONCILE_INTERVAL_SECONDS = 2.0
MAX_SUBSCRIBES_PER_CYCLE = 6

# Layout after the 8-byte discriminator (little-endian borsh, fixed-size prefix).
# Newer pump.fun TradeEvents append fee/creator fields; we decode only the stable
# leading fields and ignore the rest.
_MIN_TRADE_EVENT_LEN = 129
# Plausible unix-second bounds (2020-01-01 to 2100-01-01). A payload that shares the
# discriminator but not this layout decodes to garbage here; it must be rejected,
# not allowed to raise and tear down the whole subscription connection.
_MIN_EVENT_TIMESTAMP = 1_577_836_800
_MAX_EVENT_TIMESTAMP = 4_102_444_800


def b58encode(raw: bytes) -> str:
    value = int.from_bytes(raw, "big")
    encoded = ""
    while value > 0:
        value, remainder = divmod(value, 58)
        encoded = _B58_ALPHABET[remainder] + encoded
    pad = 0
    for byte in raw:
        if byte == 0:
            pad += 1
        else:
            break
    return "1" * pad + encoded


def decode_trade_event(data: bytes) -> Optional[dict[str, Any]]:
    """Decode a pump.fun TradeEvent payload (discriminator + borsh) into fields.

    Returns ``None`` if the payload is not a TradeEvent, is too short, or carries
    a timestamp outside the plausible range (an unsupported layout variant).
    """
    if len(data) < _MIN_TRADE_EVENT_LEN or data[:8] != TRADE_EVENT_DISCRIMINATOR:
        return None

    mint = b58encode(data[8:40])
    sol_amount, token_amount = struct.unpack_from("<QQ", data, 40)
    is_buy = data[56] != 0
    user = b58encode(data[57:89])
    (timestamp,) = struct.unpack_from("<q", data, 89)
    if not _MIN_EVENT_TIMESTAMP <= timestamp <= _MAX_EVENT_TIMESTAMP:
        return None
    virtual_sol, virtual_token, _real_sol, real_token = struct.unpack_from("<QQQQ", data, 97)

    market_cap_sol = (
        (Decimal(virtual_sol) * TOKEN_UNITS / Decimal(virtual_token)) if virtual_token else None
    )
    progress = Decimal(1) - (Decimal(real_token) / INITIAL_REAL_TOKEN_RESERVES)
    progress = max(Decimal(0), min(Decimal(1), progress))

    return {
        "mint": mint,
        "user": user,
        "is_buy": is_buy,
        "sol_amount": Decimal(sol_amount) / LAMPORTS_PER_SOL,
        "token_amount": Decimal(token_amount) / TOKEN_UNITS,
        "market_cap_sol": market_cap_sol,
        "bonding_curve_progress": progress,
        "timestamp": timestamp,
    }


def parse_trade_events(logs: list[str]) -> list[dict[str, Any]]:
    """Extract decoded TradeEvents from a transaction's log lines."""
    events = []
    for line in logs:
        if not line.startswith("Program data:"):
            continue
        encoded = line.split("Program data:", 1)[1].strip()
        try:
            payload = base64.b64decode(encoded)
        except (ValueError, TypeError):
            continue
        decoded = decode_trade_event(payload)
        if decoded is not None:
            events.append(decoded)
    return events


def should_flush(
    buffer_len: int,
    seconds_since_flush: float,
    batch_size: int = TRADE_BATCH_SIZE,
    interval: float = TRADE_FLUSH_INTERVAL_SECONDS,
) -> bool:
    if buffer_len >= batch_size:
        return True
    return buffer_len > 0 and seconds_since_flush >= interval


def plan_subscriptions(
    now: datetime,
    subscribed: dict[str, datetime],
    candidates: list[tuple[str, datetime]],
    max_watched: int,
) -> tuple[list[tuple[str, datetime]], list[str]]:
    """Decide which mints to subscribe to and which to drop.

    ``subscribed`` maps a watched mint to its window-expiry. ``candidates`` are
    recent mints (with expiry) eligible to watch. Expired subscriptions are
    dropped first, then free slots up to ``max_watched`` are filled from
    candidates not already watched. Pure so the lifecycle is unit-testable.
    """
    to_unsubscribe = [mint for mint, expiry in subscribed.items() if expiry <= now]
    active = {mint for mint in subscribed if mint not in to_unsubscribe}

    slots = max_watched - len(active)
    to_subscribe: list[tuple[str, datetime]] = []
    for mint, expiry in candidates:
        if slots <= 0:
            break
        if mint in active or expiry <= now:
            continue
        to_subscribe.append((mint, expiry))
        slots -= 1
    return to_subscribe, to_unsubscribe


def trade_event_to_normalized(
    event: dict[str, Any],
    signature: Optional[str],
    received_at: datetime,
    slot: Optional[int] = None,
) -> NormalizedEvent:
    return NormalizedEvent(
        slot=slot,
        event_type=EventType.TRADE,
        source="solana_rpc",
        received_at=received_at,
        chain_timestamp=datetime.fromtimestamp(event["timestamp"], tz=timezone.utc),
        mint=event["mint"],
        wallet=event["user"],
        side=TradeSide.BUY if event["is_buy"] else TradeSide.SELL,
        token_amount=event["token_amount"],
        sol_amount=event["sol_amount"],
        market_cap_sol=event["market_cap_sol"],
        bonding_curve_progress=event["bonding_curve_progress"],
        tx_signature=signature,
        # Everything decoded is already in typed columns, so we don't duplicate it
        # in raw_payload — at firehose scale that JSONB blob is the bulk of the DB.
        raw_payload={},
    )


class SolanaRpcTradeIngestor:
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
        self._buffer: list[NormalizedEvent] = []
        self._last_flush = time.monotonic()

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
                logger.warning("rpc feed disconnected; retrying in %.2fs: %s", sleep_for, exc)
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=sleep_for)
                delay = min(delay * 2, self.settings.reconnect_max_seconds)

    async def stop(self) -> None:
        self._stopping.set()

    async def _consume(self) -> None:
        async with connect(
            self.settings.solana_rpc_url(),
            ping_interval=self.settings.heartbeat_interval_seconds,
            ping_timeout=self.settings.heartbeat_interval_seconds,
            close_timeout=5,
            max_queue=8192,
        ) as websocket:
            self.health.mark_connected()
            await websocket.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "logsSubscribe",
                        "params": [
                            {"mentions": [PUMP_PROGRAM_ID]},
                            {"commitment": "confirmed"},
                        ],
                    }
                )
            )
            source = "helius" if self.settings.helius_api_key else "public/custom rpc"
            logger.info("subscribed to pump.fun trade logs via %s", source)

            try:
                async for raw_message in websocket:
                    if self._stopping.is_set():
                        break
                    self._handle(raw_message)
                    if should_flush(len(self._buffer), time.monotonic() - self._last_flush):
                        await self._flush()
            finally:
                await self._flush()  # don't lose buffered trades on disconnect

        self.health.mark_disconnected()

    def _handle(self, raw_message: Union[str, bytes]) -> None:
        """Decode a log notification and append any trades to the buffer."""
        self.health.record_received()
        try:
            message = json.loads(raw_message)
        except json.JSONDecodeError:
            self.health.events_rejected += 1
            return

        result = message.get("params", {}).get("result", {})
        value = result.get("value") if isinstance(result, dict) else None
        if not isinstance(value, dict) or value.get("err") is not None:
            return

        signature = value.get("signature")
        slot = (result.get("context") or {}).get("slot")
        events = parse_trade_events(value.get("logs", []))
        if not events:
            return

        received_at = datetime.now(timezone.utc)
        for event in events:
            self._buffer.append(trade_event_to_normalized(event, signature, received_at, slot))

    async def _flush(self) -> None:
        if not self._buffer:
            return
        batch = self._buffer
        self._buffer = []
        self._last_flush = time.monotonic()
        async with self.database.sessions() as session:
            stored = await EventRepository(session).add_trade_events(batch)
        self.health.events_stored += stored
        if self.publisher is not None:
            # Published after the commit; replays are deduplicated by fingerprint.
            self.publisher.offer(batch)


class SelectiveTradeIngestor:
    """Streams trades only for recently-launched tokens, within a bounded window.

    Subscribes per-mint via ``logsSubscribe`` for tokens seen in the last
    ``trade_watch_window_seconds`` (capped at ``max_watched_tokens``) and drops
    each subscription when its window expires. This keeps data/credit usage a
    small fraction of the whole-program firehose so a free Helius tier lasts.
    """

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
        self._buffer: list[NormalizedEvent] = []
        self._last_flush = time.monotonic()
        self._ws: Any = None
        self._request_id = 1000
        self._subscribed: dict[str, dict[str, Any]] = {}  # mint -> {sub_id, expiry}
        self._pending: dict[int, str] = {}  # request id -> mint awaiting sub id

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
                logger.warning("selective rpc disconnected; retrying in %.2fs: %s", sleep_for, exc)
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=sleep_for)
                delay = min(delay * 2, self.settings.reconnect_max_seconds)

    async def stop(self) -> None:
        self._stopping.set()

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    async def _consume(self) -> None:
        async with connect(
            self.settings.solana_rpc_url(),
            ping_interval=self.settings.heartbeat_interval_seconds,
            ping_timeout=self.settings.heartbeat_interval_seconds,
            close_timeout=5,
            max_queue=8192,
        ) as websocket:
            self.health.mark_connected()
            self._ws = websocket
            self._subscribed = {}  # stale subscription ids after a reconnect
            self._pending = {}
            source = "helius" if self.settings.helius_api_key else "public/custom rpc"
            logger.info("selective trade streaming via %s", source)

            reconcile = asyncio.create_task(self._reconcile_loop())
            try:
                async for raw_message in websocket:
                    if self._stopping.is_set():
                        break
                    await self._on_message(raw_message)
                    if should_flush(len(self._buffer), time.monotonic() - self._last_flush):
                        await self._flush()
            finally:
                reconcile.cancel()
                with suppress(asyncio.CancelledError):
                    await reconcile
                await self._flush()

        self.health.mark_disconnected()

    async def _reconcile_loop(self) -> None:
        while not self._stopping.is_set():
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=RECONCILE_INTERVAL_SECONDS)
            if self._stopping.is_set():
                break
            try:
                await self._reconcile()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("subscription reconcile failed")

    async def _reconcile(self) -> None:
        now = datetime.now(timezone.utc)
        candidates = await self._recent_candidates(now)
        to_subscribe, to_unsubscribe = plan_subscriptions(
            now,
            {mint: info["expiry"] for mint, info in self._subscribed.items()},
            candidates,
            self.settings.max_watched_tokens,
        )
        for mint in to_unsubscribe:
            await self._unsubscribe(mint)
        for mint, expiry in to_subscribe[:MAX_SUBSCRIBES_PER_CYCLE]:
            await self._subscribe(mint, expiry)
        self.health.watched_tokens = len(self._subscribed)

    async def _recent_candidates(self, now: datetime) -> list[tuple[str, datetime]]:
        window = timedelta(seconds=self.settings.trade_watch_window_seconds)
        cutoff = now - window
        async with self.database.sessions() as session:
            result = await session.execute(
                select(Token.mint, Token.first_seen_at)
                .where(Token.first_seen_at >= cutoff)
                .order_by(Token.first_seen_at.desc())
                .limit(self.settings.max_watched_tokens * 2)
            )
            candidates = [(mint, first_seen + window) for mint, first_seen in result.all()]
            # Keep open paper positions watched (far expiry) so we capture their
            # post-entry price path for exit monitoring.
            open_positions = await session.execute(
                select(PaperPosition.mint).where(PaperPosition.status == "open")
            )
            held = {mint for (mint,) in open_positions.all()}
        far = now + timedelta(days=1)
        # Held positions FIRST: plan_subscriptions fills slots front-to-back,
        # and fresh launches alone saturate the cap every cycle — appending
        # holds at the tail meant they were never actually subscribed, so no
        # post-entry prices were ever captured (the zombie-position epidemic).
        return [(mint, far) for mint in held] + [
            (mint, expiry) for mint, expiry in candidates if mint not in held
        ]

    async def _subscribe(self, mint: str, expiry: datetime) -> None:
        request_id = self._next_id()
        self._pending[request_id] = mint
        self._subscribed[mint] = {"sub_id": None, "expiry": expiry}
        await self._ws.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "logsSubscribe",
                    "params": [{"mentions": [mint]}, {"commitment": "confirmed"}],
                }
            )
        )

    async def _unsubscribe(self, mint: str) -> None:
        info = self._subscribed.pop(mint, None)
        for request_id, pending_mint in list(self._pending.items()):
            if pending_mint == mint:
                self._pending.pop(request_id, None)
        if info and info["sub_id"] is not None:
            await self._send_unsubscribe(info["sub_id"])

    async def _send_unsubscribe(self, sub_id: int) -> None:
        await self._ws.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": self._next_id(),
                    "method": "logsUnsubscribe",
                    "params": [sub_id],
                }
            )
        )

    async def _on_message(self, raw_message: Union[str, bytes]) -> None:
        self.health.record_received()
        self.health.bytes_received += len(raw_message)
        try:
            message = json.loads(raw_message)
        except json.JSONDecodeError:
            self.health.events_rejected += 1
            return

        if message.get("method") == "logsNotification":
            result = message.get("params", {}).get("result", {})
            value = result.get("value") if isinstance(result, dict) else None
            if not isinstance(value, dict) or value.get("err") is not None:
                return
            events = parse_trade_events(value.get("logs", []))
            if not events:
                return
            received_at = datetime.now(timezone.utc)
            signature = value.get("signature")
            slot = (result.get("context") or {}).get("slot")
            for event in events:
                self._buffer.append(trade_event_to_normalized(event, signature, received_at, slot))
            return

        # Subscription acknowledgement: map the request to its subscription id.
        if "result" in message and "id" in message:
            mint = self._pending.pop(message["id"], None)
            if mint is None or not isinstance(message["result"], int):
                return
            if mint in self._subscribed:
                self._subscribed[mint]["sub_id"] = message["result"]
            else:
                # The window expired before the ack arrived; drop the orphan.
                await self._send_unsubscribe(message["result"])

    async def _flush(self) -> None:
        if not self._buffer:
            return
        batch = self._buffer
        self._buffer = []
        self._last_flush = time.monotonic()
        async with self.database.sessions() as session:
            stored = await EventRepository(session).add_trade_events(batch)
        self.health.events_stored += stored
        if self.publisher is not None:
            # Published after the commit; replays are deduplicated by fingerprint.
            self.publisher.offer(batch)
