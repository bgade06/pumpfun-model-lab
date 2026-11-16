"""Wire contract for the ephemeral live-event channel."""

import json
from dataclasses import dataclass
from typing import Any, Optional

from pumpfun_intelligence.events import EventType, NormalizedEvent, event_fingerprint

LIVE_EVENT_CHANNEL = "pumpfun:live-events:v1"
LIVE_EVENT_SCHEMA = "live_event_v1"
STREAMABLE_EVENT_TYPES = frozenset(
    {
        EventType.NEW_TOKEN.value,
        EventType.TRADE.value,
        EventType.MIGRATION.value,
        EventType.PRICE_SNAPSHOT.value,
    }
)


def _text(value: Any) -> Optional[str]:
    # Decimals travel as strings so subscribers never inherit float rounding.
    return None if value is None else str(value)


def live_event_payload(event: NormalizedEvent) -> dict[str, Any]:
    """Project a stored event onto the compact subscriber contract.

    The raw provider payload is intentionally omitted: it is large, provider
    specific, and already retained in the append-only PostgreSQL log.
    """

    return {
        "schema_version": LIVE_EVENT_SCHEMA,
        # Publication is at-least-once, so subscribers deduplicate on this identity.
        "fingerprint": event_fingerprint(event),
        "event_type": event.event_type.value,
        "source": event.source,
        "mint": event.mint,
        "name": event.name,
        "symbol": event.symbol,
        "wallet": event.wallet,
        "side": event.side.value if event.side else None,
        "sol_amount": _text(event.sol_amount),
        "token_amount": _text(event.token_amount),
        "market_cap_sol": _text(event.market_cap_sol),
        "bonding_curve_progress": _text(event.bonding_curve_progress),
        "tx_signature": event.tx_signature,
        "slot": event.slot,
        "event_timestamp": event.chain_timestamp.isoformat() if event.chain_timestamp else None,
        "received_at": event.received_at.isoformat(),
    }


def live_event_message(event: NormalizedEvent) -> str:
    return json.dumps(live_event_payload(event), separators=(",", ":"))


@dataclass(frozen=True)
class StreamFilter:
    """Server-side subscription filter; ``None`` means no restriction."""

    event_types: Optional[frozenset[str]] = None
    mint: Optional[str] = None

    def matches(self, payload: dict[str, Any]) -> bool:
        if self.event_types is not None and payload.get("event_type") not in self.event_types:
            return False
        if self.mint is not None and payload.get("mint") != self.mint:
            return False
        return True

    def describe(self) -> dict[str, Any]:
        return {
            "event_types": sorted(self.event_types) if self.event_types is not None else None,
            "mint": self.mint,
        }
