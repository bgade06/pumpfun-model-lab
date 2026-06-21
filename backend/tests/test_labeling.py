from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from pumpfun_intelligence.labeling import compute_outcome_labels

BASE = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)


def token(
    *,
    initial: Optional[str] = "30",
    migrated: bool = False,
    migrated_at: Optional[datetime] = None,
    creator: str = "dev",
    first_seen: datetime = BASE,
) -> SimpleNamespace:
    return SimpleNamespace(
        mint="mint",
        initial_market_cap_sol=Decimal(initial) if initial is not None else None,
        migrated=migrated,
        migrated_at=migrated_at,
        creator_wallet=creator,
        first_seen_at=first_seen,
    )


def trade(side: str, wallet: str, market_cap: str, offset: int) -> SimpleNamespace:
    return SimpleNamespace(
        side=side,
        wallet=wallet,
        market_cap_sol=Decimal(market_cap),
        event_timestamp=BASE + timedelta(seconds=offset),
        received_at=BASE + timedelta(seconds=offset),
    )


def test_immature_non_migrated_token_is_not_finalizable() -> None:
    labels = compute_outcome_labels(
        token(),
        [],
        now=BASE + timedelta(seconds=100),
        horizon_seconds=3600,
    )

    assert labels is None


def test_mature_non_migrated_token_is_labeled_not_graduated() -> None:
    labels = compute_outcome_labels(
        token(),
        [],
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.graduated is False
    # No trade data observed -> movement labels stay unknown rather than fabricated.
    assert labels.peak_market_cap_sol is None
    assert labels.max_drawdown is None
    assert labels.return_2x is None
    assert labels.rugged is None
    assert labels.dev_sold_early is None


def test_migrated_token_is_graduated_regardless_of_age() -> None:
    grad_time = BASE + timedelta(seconds=120)
    labels = compute_outcome_labels(
        token(migrated=True, migrated_at=grad_time),
        [],
        now=BASE + timedelta(seconds=180),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.graduated is True
    assert labels.graduated_at == grad_time


def test_peak_drawdown_and_returns_from_trade_series() -> None:
    events = [
        trade("buy", "a", "90", 10),   # 3x peak
        trade("buy", "b", "60", 20),
        trade("sell", "c", "30", 30),  # back to initial
    ]
    labels = compute_outcome_labels(
        token(initial="30"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.peak_market_cap_sol == Decimal("90")
    assert labels.return_2x is True
    assert labels.return_5x is False
    # Peak 90 -> trough 30 is a 2/3 drawdown, below the 0.85 rug threshold.
    assert labels.max_drawdown == Decimal("60") / Decimal("90")
    assert labels.rugged is False


def test_rug_is_flagged_on_severe_collapse() -> None:
    events = [
        trade("buy", "a", "100", 10),
        trade("sell", "b", "5", 60),  # 95% collapse
    ]
    labels = compute_outcome_labels(
        token(initial="30"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.rugged is True
    assert labels.max_drawdown >= Decimal("0.85")


def test_early_dev_sell_is_flagged() -> None:
    events = [
        trade("buy", "a", "40", 10),
        trade("sell", "dev", "35", 60),  # creator sells within early window
    ]
    labels = compute_outcome_labels(
        token(initial="30", creator="dev"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.dev_sold_early is True
