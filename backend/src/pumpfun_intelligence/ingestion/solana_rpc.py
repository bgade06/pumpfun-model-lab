"""Free on-chain trade ingestion via a Solana RPC websocket.

PumpPortal meters its trade stream; the same data is available for free on-chain.
We ``logsSubscribe`` to the pump.fun program and decode its Anchor ``TradeEvent``
logs (emitted as ``Program data:`` base64) into the same normalized TRADE events
the rest of the pipeline consumes. No API key, wallet, or provider fee.
"""

import asyncio
import base64
import hashlib
import json
import logging
import random
import struct
from contextlib import suppress
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Union

from websockets.asyncio.client import connect

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType, NormalizedEvent, TradeSide
from pumpfun_intelligence.ingestion.health import FeedHealth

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

# Layout after the 8-byte discriminator (little-endian borsh, fixed-size prefix).
# Newer pump.fun TradeEvents append fee/creator fields; we decode only the stable
# leading fields and ignore the rest.
_MIN_TRADE_EVENT_LEN = 129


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

    Returns ``None`` if the payload is not a TradeEvent or is too short.
    """
    if len(data) < _MIN_TRADE_EVENT_LEN or data[:8] != TRADE_EVENT_DISCRIMINATOR:
        return None

    mint = b58encode(data[8:40])
    sol_amount, token_amount = struct.unpack_from("<QQ", data, 40)
    is_buy = data[56] != 0
    user = b58encode(data[57:89])
    (timestamp,) = struct.unpack_from("<q", data, 89)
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


def trade_event_to_normalized(
    event: dict[str, Any], signature: Optional[str], received_at: datetime
) -> NormalizedEvent:
    return NormalizedEvent(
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
        raw_payload={"signature": signature, **{k: str(v) for k, v in event.items()}},
    )


class SolanaRpcTradeIngestor:
    def __init__(self, settings: Settings, database: Database, health: FeedHealth) -> None:
        self.settings = settings
        self.database = database
        self.health = health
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

            async for raw_message in websocket:
                if self._stopping.is_set():
                    break
                await self._handle(raw_message)

        self.health.mark_disconnected()

    async def _handle(self, raw_message: Union[str, bytes]) -> None:
        self.health.record_received()
        try:
            message = json.loads(raw_message)
        except json.JSONDecodeError:
            self.health.events_rejected += 1
            return

        value = message.get("params", {}).get("result", {}).get("value")
        if not isinstance(value, dict) or value.get("err") is not None:
            return

        signature = value.get("signature")
        events = parse_trade_events(value.get("logs", []))
        if not events:
            return

        received_at = datetime.now(timezone.utc)
        async with self.database.sessions() as session:
            repository = EventRepository(session)
            for event in events:
                normalized = trade_event_to_normalized(event, signature, received_at)
                await repository.add(normalized)
                self.health.events_stored += 1
