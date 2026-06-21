from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from pumpfun_intelligence.token_state import aggregate_trades

BASE = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)


def trade(
    side: str,
    wallet: str,
    sol: str,
    tokens: str,
    *,
    market_cap: Optional[str] = None,
    bonding_progress: Optional[str] = None,
    offset: int = 0,
) -> SimpleNamespace:
    return SimpleNamespace(
        side=side,
        wallet=wallet,
        sol_amount=Decimal(sol),
        token_amount=Decimal(tokens),
        market_cap_sol=Decimal(market_cap) if market_cap is not None else None,
        bonding_curve_progress=(
            Decimal(bonding_progress) if bonding_progress is not None else None
        ),
        event_timestamp=BASE + timedelta(seconds=offset),
        received_at=BASE + timedelta(seconds=offset),
    )


def test_empty_stream_is_zeroed() -> None:
    state = aggregate_trades([])

    assert state.trade_count == 0
    assert state.has_trades is False
    assert state.estimated_holders == 0
    assert state.top_holder_share is None
    assert state.market_cap_growth is None


def test_flow_volume_and_unique_wallets() -> None:
    events = [
        trade("buy", "a", "2", "100", market_cap="30", offset=1),
        trade("buy", "b", "1", "50", market_cap="32", offset=2),
        trade("sell", "a", "0.5", "20", market_cap="31", offset=3),
    ]

    state = aggregate_trades(events, creator_wallet="dev", initial_market_cap_sol=Decimal("28"))

    assert state.trade_count == 3
    assert state.buy_count == 2
    assert state.sell_count == 1
    assert state.unique_wallets == 2
    assert state.unique_buyers == 2
    assert state.unique_sellers == 1
    assert state.buy_sol_volume == Decimal("3")
    assert state.sell_sol_volume == Decimal("0.5")
    assert state.sol_volume == Decimal("3.5")
    assert state.net_sol_flow == Decimal("2.5")
    assert state.buy_sell_count_ratio == 2.0
    # Latest market cap is the most recent event by timestamp, not insertion order.
    assert state.latest_market_cap_sol == Decimal("31")
    assert state.peak_market_cap_sol == Decimal("32")
    assert state.market_cap_growth == round(31 / 28, 6)


def test_holder_concentration_uses_net_balances() -> None:
    events = [
        trade("buy", "whale", "10", "1000", offset=1),
        trade("buy", "small", "1", "100", offset=2),
        trade("sell", "whale", "2", "200", offset=3),
    ]

    state = aggregate_trades(events)

    # whale net 800, small net 100 -> two holders, whale holds 800/900.
    assert state.estimated_holders == 2
    assert state.top_holder_share == round(800 / 900, 6)
    assert state.top5_holder_share == 1.0


def test_fully_exited_wallet_is_not_a_holder() -> None:
    events = [
        trade("buy", "flipper", "5", "500", offset=1),
        trade("sell", "flipper", "6", "500", offset=2),
    ]

    state = aggregate_trades(events)

    assert state.estimated_holders == 0
    assert state.top_holder_share is None


def test_creator_sell_is_flagged() -> None:
    events = [
        trade("buy", "buyer", "5", "500", offset=1),
        trade("sell", "dev", "3", "400", offset=2),
    ]

    state = aggregate_trades(events, creator_wallet="dev")

    assert state.creator_sold is True
    assert state.creator_sell_sol == Decimal("3")


def test_latest_bonding_curve_progress_tracks_most_recent() -> None:
    events = [
        trade("buy", "a", "1", "100", bonding_progress="0.2", offset=1),
        trade("buy", "b", "1", "100", bonding_progress="0.45", offset=5),
        trade("buy", "c", "1", "100", offset=8),  # no bonding progress reported
    ]

    state = aggregate_trades(events)

    assert state.latest_bonding_curve_progress == Decimal("0.45")


def test_as_of_excludes_later_events() -> None:
    events = [
        trade("buy", "a", "1", "100", offset=10),
        trade("buy", "b", "1", "100", offset=120),
    ]

    state = aggregate_trades(events, as_of=BASE + timedelta(seconds=60))

    assert state.trade_count == 1
    assert state.unique_wallets == 1
