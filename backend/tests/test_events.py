import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from pumpfun_intelligence.events import (
    EventNormalizationError,
    EventType,
    TradeSide,
    normalize_pumpportal_event,
)

FIXTURES = Path(__file__).parent / "fixtures"
RECEIVED_AT = datetime(2025, 1, 1, tzinfo=timezone.utc)


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_normalizes_new_token_without_losing_raw_payload() -> None:
    payload = load_fixture("new_token.json")
    event = normalize_pumpportal_event(payload, RECEIVED_AT)

    assert event.event_type is EventType.NEW_TOKEN
    assert event.mint == payload["mint"]
    assert event.creator_wallet == payload["traderPublicKey"]
    assert event.sol_amount == Decimal("1.25")
    assert event.market_cap_sol == Decimal("31.7")
    assert event.received_at == RECEIVED_AT
    assert event.raw_payload == payload


def test_normalizes_buy_trade_and_millisecond_timestamp() -> None:
    event = normalize_pumpportal_event(load_fixture("trade.json"), RECEIVED_AT)

    assert event.event_type is EventType.TRADE
    assert event.side is TradeSide.BUY
    assert event.token_amount == Decimal("500000")
    assert event.sol_amount == Decimal("0.42")
    assert event.chain_timestamp == datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_normalizes_migration() -> None:
    event = normalize_pumpportal_event(
        {
            "txType": "migration",
            "mint": "mint",
            "poolAddress": "pool",
            "signature": "signature",
        },
        RECEIVED_AT,
    )

    assert event.event_type is EventType.MIGRATION
    assert event.amm_pool == "pool"


def test_preserves_unknown_messages_for_raw_storage() -> None:
    payload = {"message": "subscription successful"}
    event = normalize_pumpportal_event(payload, RECEIVED_AT)

    assert event.event_type is EventType.UNKNOWN
    assert event.raw_payload == payload


def test_rejects_recognized_event_without_mint() -> None:
    with pytest.raises(EventNormalizationError, match="missing mint"):
        normalize_pumpportal_event({"txType": "buy"}, RECEIVED_AT)


def test_rejects_invalid_numeric_value() -> None:
    with pytest.raises(EventNormalizationError, match="invalid numeric"):
        normalize_pumpportal_event(
            {"txType": "buy", "mint": "mint", "solAmount": "many"}, RECEIVED_AT
        )
