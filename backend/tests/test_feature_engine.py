from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from pumpfun_intelligence.feature_engine import (
    FEATURE_WINDOWS,
    build_feature_payload,
    structural_feature_payload,
)
from pumpfun_intelligence.token_state import aggregate_trades

BASE = datetime(2026, 6, 20, tzinfo=timezone.utc)


def _token() -> SimpleNamespace:
    return SimpleNamespace(
        initial_market_cap_sol=Decimal("28"),
        metadata_uri="ipfs://metadata",
        name="Token",
        symbol="TOK",
        first_seen_at=BASE,
    )


def test_feature_windows_match_vault_spec() -> None:
    assert FEATURE_WINDOWS == (5, 15, 30, 60, 300)


def test_structural_payload_is_explicitly_incomplete() -> None:
    token = SimpleNamespace(
        initial_market_cap_sol=Decimal("31.25"),
        metadata_uri="ipfs://metadata",
        name="Token",
        symbol="TOK",
        first_seen_at=datetime(2026, 6, 20, tzinfo=timezone.utc),
    )

    payload = structural_feature_payload(
        token,
        creator_prior_launches=4,
        creator_prior_graduates=1,
        generation_mode="historical_backfill",
    )

    assert payload["creator_prior_launches"] == 4
    assert payload["creator_prior_graduates"] == 1
    assert payload["initial_market_cap_sol"] == 31.25
    assert payload["data_completeness"] == 0.25
    assert "buy/sell flow" in payload["missing_signals"]


def test_payload_without_trades_matches_structural_baseline() -> None:
    state = aggregate_trades([])

    payload = build_feature_payload(
        _token(),
        creator_prior_launches=2,
        creator_prior_graduates=0,
        generation_mode="live",
        trade_state=state,
    )

    assert payload["data_completeness"] == 0.25
    assert payload["signals_present"] == ["creator_history"]
    assert "buy/sell flow" in payload["missing_signals"]
    assert payload["trade_count"] == 0


def test_payload_with_trades_raises_completeness_and_shrinks_gaps() -> None:
    events = [
        SimpleNamespace(
            side="buy",
            wallet="a",
            sol_amount=Decimal("2"),
            token_amount=Decimal("100"),
            market_cap_sol=Decimal("35"),
            bonding_curve_progress=Decimal("0.3"),
            event_timestamp=BASE + timedelta(seconds=10),
            received_at=BASE + timedelta(seconds=10),
        ),
        SimpleNamespace(
            side="sell",
            wallet="b",
            sol_amount=Decimal("1"),
            token_amount=Decimal("40"),
            market_cap_sol=Decimal("33"),
            bonding_curve_progress=Decimal("0.28"),
            event_timestamp=BASE + timedelta(seconds=20),
            received_at=BASE + timedelta(seconds=20),
        ),
    ]
    state = aggregate_trades(events, initial_market_cap_sol=Decimal("28"))

    payload = build_feature_payload(
        _token(),
        creator_prior_launches=2,
        creator_prior_graduates=0,
        generation_mode="live",
        trade_state=state,
    )

    assert payload["data_completeness"] == 1.0
    assert set(payload["signals_present"]) == {
        "creator_history",
        "trade_flow",
        "holder_distribution",
        "market_dynamics",
        "bonding_curve",
    }
    assert "buy/sell flow" not in payload["missing_signals"]
    # Phase 3 wallet-intelligence signals remain explicitly unavailable.
    assert "smart wallet involvement" in payload["missing_signals"]
    assert payload["trade_count"] == 2
    assert payload["net_sol_flow"] == 1.0
    assert payload["latest_bonding_curve_progress"] == 0.28
