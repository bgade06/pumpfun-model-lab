"""Provider-neutral event contract at the ingestion boundary."""

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class EventType(str, Enum):
    NEW_TOKEN = "new_token"
    TRADE = "trade"
    MIGRATION = "migration"
    # Synthetic post-graduation price point (Jupiter poll), not an on-chain trade.
    PRICE_SNAPSHOT = "price_snapshot"
    UNKNOWN = "unknown"


class TradeSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class NormalizedEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_type: EventType
    source: str
    received_at: datetime
    chain_timestamp: Optional[datetime] = None
    mint: Optional[str] = None
    wallet: Optional[str] = None
    creator_wallet: Optional[str] = None
    name: Optional[str] = None
    symbol: Optional[str] = None
    metadata_uri: Optional[str] = None
    bonding_curve_address: Optional[str] = None
    side: Optional[TradeSide] = None
    token_amount: Optional[Decimal] = None
    sol_amount: Optional[Decimal] = None
    market_cap_sol: Optional[Decimal] = None
    bonding_curve_progress: Optional[Decimal] = None
    tx_signature: Optional[str] = None
    # Solana slot from the RPC context; null when a provider omits it.
    slot: Optional[int] = None
    amm_pool: Optional[str] = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class EventNormalizationError(ValueError):
    pass


def _identity_number(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except InvalidOperation:
        return str(value)


def event_fingerprint(event: Any) -> str:
    """Return a stable identity for provider replays and cross-source transactions."""

    event_type = getattr(getattr(event, "event_type", None), "value", None) or getattr(
        event, "event_type", None
    )
    side = getattr(getattr(event, "side", None), "value", None) or getattr(event, "side", None)
    signature = getattr(event, "tx_signature", None)
    if signature:
        identity = {
            "kind": "transaction",
            "event_type": event_type,
            "mint": getattr(event, "mint", None),
            "side": side,
            "tx_signature": signature,
            "wallet": getattr(event, "wallet", None),
            "token_amount": _identity_number(getattr(event, "token_amount", None)),
            "sol_amount": _identity_number(getattr(event, "sol_amount", None)),
        }
    else:
        timestamp = getattr(event, "chain_timestamp", None) or getattr(
            event, "event_timestamp", None
        )
        identity = {
            "kind": "provider_event",
            "source": getattr(event, "source", None),
            "event_type": event_type,
            "mint": getattr(event, "mint", None),
            "wallet": getattr(event, "wallet", None),
            "side": side,
            "token_amount": _identity_number(getattr(event, "token_amount", None)),
            "sol_amount": _identity_number(getattr(event, "sol_amount", None)),
            "market_cap_sol": _identity_number(getattr(event, "market_cap_sol", None)),
            "timestamp": timestamp.isoformat() if timestamp else None,
            "raw_payload": getattr(event, "raw_payload", {}),
        }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def deduplicate_events(events: Iterable[Any]) -> list[Any]:
    """Keep the earliest stored representative of each provider event identity."""

    unique: dict[str, Any] = {}
    for event in sorted(events, key=lambda item: getattr(item, "id", 0) or 0):
        unique.setdefault(event_fingerprint(event), event)
    return list(unique.values())


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:
        raise EventNormalizationError(f"invalid numeric value: {value!r}") from exc


def _timestamp(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise EventNormalizationError(f"invalid timestamp: {value!r}") from exc
    raise EventNormalizationError(f"invalid timestamp type: {type(value).__name__}")


def _event_type(payload: dict[str, Any]) -> EventType:
    tx_type = str(payload.get("txType") or payload.get("eventType") or "").lower()
    if tx_type in {"create", "new_token", "newtoken"}:
        return EventType.NEW_TOKEN
    if tx_type in {"buy", "sell", "trade"}:
        return EventType.TRADE
    if tx_type in {"migration", "migrate", "complete"}:
        return EventType.MIGRATION
    return EventType.UNKNOWN


def normalize_pumpportal_event(
    payload: dict[str, Any], received_at: Optional[datetime] = None
) -> NormalizedEvent:
    if not isinstance(payload, dict):
        raise EventNormalizationError("payload must be an object")

    event_type = _event_type(payload)
    mint = payload.get("mint") or payload.get("tokenAddress")
    if event_type is not EventType.UNKNOWN and not mint:
        raise EventNormalizationError("recognized event is missing mint")

    tx_type = str(payload.get("txType") or "").lower()
    side = TradeSide(tx_type) if tx_type in {"buy", "sell"} else None
    timestamp_value = payload.get("timestamp") or payload.get("blockTime")

    return NormalizedEvent(
        event_type=event_type,
        source="pumpportal",
        received_at=received_at or datetime.now(timezone.utc),
        chain_timestamp=_timestamp(timestamp_value),
        mint=mint,
        wallet=payload.get("traderPublicKey") or payload.get("wallet"),
        creator_wallet=(
            payload.get("traderPublicKey") if event_type is EventType.NEW_TOKEN else None
        ),
        name=payload.get("name"),
        symbol=payload.get("symbol"),
        metadata_uri=payload.get("uri") or payload.get("metadataUri"),
        bonding_curve_address=payload.get("bondingCurveKey"),
        side=side,
        token_amount=_decimal(payload.get("tokenAmount")),
        sol_amount=_decimal(payload.get("solAmount") or payload.get("initialBuy")),
        market_cap_sol=_decimal(payload.get("marketCapSol")),
        bonding_curve_progress=_decimal(payload.get("bondingCurveProgress")),
        tx_signature=payload.get("signature") or payload.get("txSignature"),
        amm_pool=payload.get("pool") or payload.get("poolAddress"),
        raw_payload=payload,
    )
