"""Live token state derived from raw trade events.

Milestone 1 stores every trade in ``token_events`` but never rolls them up. This
module turns that raw stream into the windowed aggregates the feature engine and
dashboard need: buy/sell flow, SOL volume, holder estimates, concentration, and
creator-sell behaviour. The aggregation is a pure function so it can be unit
tested without a database; thin DB helpers load events and call into it.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Token, TokenEvent
from pumpfun_intelligence.events import EventType

# Wallets holding at least this many net tokens count as holders. Pump.fun token
# amounts are large integers, so a small positive threshold filters dust/rounding.
HOLDER_DUST_THRESHOLD = Decimal("0.000001")


def _decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal(0)
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _side(event: Any) -> Optional[str]:
    side = getattr(event, "side", None)
    return getattr(side, "value", side)


def _event_time(event: Any) -> Optional[datetime]:
    return getattr(event, "event_timestamp", None) or getattr(event, "received_at", None)


def _float(value: Optional[Decimal]) -> Optional[float]:
    return float(value) if value is not None else None


@dataclass(frozen=True)
class TokenTradeState:
    """Aggregated trade activity for a single token as of a point in time."""

    trade_count: int
    buy_count: int
    sell_count: int
    unique_wallets: int
    unique_buyers: int
    unique_sellers: int
    estimated_holders: int
    buy_sol_volume: Decimal
    sell_sol_volume: Decimal
    sol_volume: Decimal
    net_sol_flow: Decimal
    buy_sell_count_ratio: Optional[float]
    top_holder_share: Optional[float]
    top5_holder_share: Optional[float]
    latest_market_cap_sol: Optional[Decimal]
    peak_market_cap_sol: Optional[Decimal]
    market_cap_growth: Optional[float]
    latest_bonding_curve_progress: Optional[Decimal]
    creator_sold: bool
    creator_sell_sol: Decimal
    last_trade_at: Optional[datetime]

    @property
    def has_trades(self) -> bool:
        return self.trade_count > 0

    def as_features(self) -> dict[str, Any]:
        """Flatten into JSON-friendly feature columns."""
        return {
            "trade_count": self.trade_count,
            "buy_count": self.buy_count,
            "sell_count": self.sell_count,
            "buy_sell_count_ratio": self.buy_sell_count_ratio,
            "sol_volume": _float(self.sol_volume),
            "buy_sol_volume": _float(self.buy_sol_volume),
            "sell_sol_volume": _float(self.sell_sol_volume),
            "net_sol_flow": _float(self.net_sol_flow),
            "unique_wallets": self.unique_wallets,
            "unique_buyers": self.unique_buyers,
            "unique_sellers": self.unique_sellers,
            "estimated_holders": self.estimated_holders,
            "top_holder_share": self.top_holder_share,
            "top5_holder_share": self.top5_holder_share,
            "latest_market_cap_sol": _float(self.latest_market_cap_sol),
            "peak_market_cap_sol": _float(self.peak_market_cap_sol),
            "market_cap_growth": self.market_cap_growth,
            "latest_bonding_curve_progress": _float(self.latest_bonding_curve_progress),
            "creator_sold": self.creator_sold,
            "creator_sell_sol": _float(self.creator_sell_sol),
        }


def _ratio(numerator: float, denominator: float) -> Optional[float]:
    return round(numerator / denominator, 6) if denominator else None


def aggregate_trades(
    events: Iterable[Any],
    *,
    creator_wallet: Optional[str] = None,
    initial_market_cap_sol: Optional[Decimal] = None,
    as_of: Optional[datetime] = None,
) -> TokenTradeState:
    """Roll up trade events into a :class:`TokenTradeState`.

    Events may arrive unordered; market-cap "latest" tracks the most recent event
    by timestamp. Events after ``as_of`` are ignored so windowed snapshots are
    reproducible. Holder balances are net token flow per wallet, which is an
    approximation: the feed does not expose true on-chain balances.
    """
    buy_count = sell_count = 0
    buy_sol = sell_sol = creator_sell_sol = Decimal(0)
    wallets: set[str] = set()
    buyers: set[str] = set()
    sellers: set[str] = set()
    net_tokens: dict[str, Decimal] = {}
    latest_market_cap: Optional[Decimal] = None
    latest_market_cap_time: Optional[datetime] = None
    peak_market_cap: Optional[Decimal] = None
    latest_bonding_progress: Optional[Decimal] = None
    latest_bonding_progress_time: Optional[datetime] = None
    last_trade_at: Optional[datetime] = None

    for event in events:
        timestamp = _event_time(event)
        if as_of is not None and timestamp is not None and timestamp > as_of:
            continue

        side = _side(event)
        wallet = getattr(event, "wallet", None)
        sol_amount = _decimal(getattr(event, "sol_amount", None))
        token_amount = _decimal(getattr(event, "token_amount", None))
        market_cap = getattr(event, "market_cap_sol", None)

        if wallet:
            wallets.add(wallet)
        if side == "buy":
            buy_count += 1
            buy_sol += sol_amount
            if wallet:
                buyers.add(wallet)
                net_tokens[wallet] = net_tokens.get(wallet, Decimal(0)) + token_amount
        elif side == "sell":
            sell_count += 1
            sell_sol += sol_amount
            if wallet:
                sellers.add(wallet)
                net_tokens[wallet] = net_tokens.get(wallet, Decimal(0)) - token_amount
                if creator_wallet and wallet == creator_wallet:
                    creator_sell_sol += sol_amount

        if market_cap is not None:
            market_cap = _decimal(market_cap)
            peak_market_cap = (
                market_cap if peak_market_cap is None else max(peak_market_cap, market_cap)
            )
            if latest_market_cap_time is None or (
                timestamp is not None and timestamp >= latest_market_cap_time
            ):
                latest_market_cap = market_cap
                latest_market_cap_time = timestamp

        bonding_progress = getattr(event, "bonding_curve_progress", None)
        if bonding_progress is not None:
            bonding_progress = _decimal(bonding_progress)
            if latest_bonding_progress_time is None or (
                timestamp is not None and timestamp >= latest_bonding_progress_time
            ):
                latest_bonding_progress = bonding_progress
                latest_bonding_progress_time = timestamp

        if timestamp is not None:
            last_trade_at = timestamp if last_trade_at is None else max(last_trade_at, timestamp)

    positive_balances = sorted(
        (balance for balance in net_tokens.values() if balance > HOLDER_DUST_THRESHOLD),
        reverse=True,
    )
    total_held = sum(positive_balances, Decimal(0))
    top_holder_share = (
        round(float(positive_balances[0] / total_held), 6)
        if positive_balances and total_held > 0
        else None
    )
    top5_holder_share = (
        round(float(sum(positive_balances[:5], Decimal(0)) / total_held), 6)
        if positive_balances and total_held > 0
        else None
    )

    market_cap_growth: Optional[float] = None
    if latest_market_cap is not None and initial_market_cap_sol:
        initial = _decimal(initial_market_cap_sol)
        if initial > 0:
            market_cap_growth = round(float(latest_market_cap / initial), 6)

    return TokenTradeState(
        trade_count=buy_count + sell_count,
        buy_count=buy_count,
        sell_count=sell_count,
        unique_wallets=len(wallets),
        unique_buyers=len(buyers),
        unique_sellers=len(sellers),
        estimated_holders=len(positive_balances),
        buy_sol_volume=buy_sol,
        sell_sol_volume=sell_sol,
        sol_volume=buy_sol + sell_sol,
        net_sol_flow=buy_sol - sell_sol,
        buy_sell_count_ratio=_ratio(buy_count, sell_count),
        top_holder_share=top_holder_share,
        top5_holder_share=top5_holder_share,
        latest_market_cap_sol=latest_market_cap,
        peak_market_cap_sol=peak_market_cap,
        market_cap_growth=market_cap_growth,
        latest_bonding_curve_progress=latest_bonding_progress,
        creator_sold=creator_sell_sol > 0,
        creator_sell_sol=creator_sell_sol,
        last_trade_at=last_trade_at,
    )


async def load_trade_events(session: AsyncSession, mint: str) -> list[TokenEvent]:
    result = await session.execute(
        select(TokenEvent)
        .where(TokenEvent.mint == mint, TokenEvent.event_type == EventType.TRADE.value)
        .order_by(TokenEvent.event_timestamp.asc())
    )
    return list(result.scalars().all())


async def compute_live_token_state(
    session: AsyncSession, token: Token, as_of: Optional[datetime] = None
) -> TokenTradeState:
    trades = await load_trade_events(session, token.mint)
    return aggregate_trades(
        trades,
        creator_wallet=token.creator_wallet,
        initial_market_cap_sol=token.initial_market_cap_sol,
        as_of=as_of,
    )


# --- bundle signatures (Wallet_Graph_Plan Phase A) ---

BUNDLE_EARLY_TRADES = 20  # window of first trades examined for coordination


@dataclass(frozen=True)
class BundleSignature:
    """Same-slot coordination fingerprint from a token's earliest trades.

    Professional operators land multi-wallet buys in the same (or adjacent)
    slot via bundles; stragglers arrive spread across slots. ``None`` slots
    (sources that don't expose them) are ignored; ``observed`` says how many
    early trades actually carried a slot.
    """

    observed: int
    first_slot_buyers: int          # distinct buyers in the very first slot
    early_two_slot_share: float     # share of early buys within first 2 slots
    distinct_early_slots: int
    bundled: bool                   # >=3 buyers in first slot OR >=60% in 2 slots


def bundle_signature(events: Iterable[Any]) -> BundleSignature:
    early: list[tuple[int, Optional[str]]] = []
    for event in events:
        if _side(event) != "buy":
            continue
        slot = getattr(event, "slot", None)
        if slot is None:
            continue
        early.append((int(slot), getattr(event, "wallet", None)))
        if len(early) >= BUNDLE_EARLY_TRADES:
            break

    if not early:
        return BundleSignature(0, 0, 0.0, 0, False)

    first_slot = min(slot for slot, _ in early)
    first_slot_buyers = len(
        {wallet for slot, wallet in early if slot == first_slot and wallet}
    )
    within_two = sum(1 for slot, _ in early if slot <= first_slot + 1)
    share = within_two / len(early)
    distinct = len({slot for slot, _ in early})
    return BundleSignature(
        observed=len(early),
        first_slot_buyers=first_slot_buyers,
        early_two_slot_share=round(share, 4),
        distinct_early_slots=distinct,
        bundled=first_slot_buyers >= 3 or (len(early) >= 5 and share >= 0.6),
    )
