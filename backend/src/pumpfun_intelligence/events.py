from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class EventType(str, Enum):
    NEW_TOKEN = "new_token"
    TRADE = "trade"
    MIGRATION = "migration"
    # Synthetic post-graduation price point (Jupiter poll), not an on-chain
    # trade: only the paper monitor's price series consumes these.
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
    # Solana slot the trade landed in (from the RPC notification context).
    # Same-slot multi-wallet buys are the bundle fingerprint (Wallet_Graph_Plan
    # Phase A); None for sources that don't expose it.
    slot: Optional[int] = None
    amm_pool: Optional[str] = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class EventNormalizationError(ValueError):
    pass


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
