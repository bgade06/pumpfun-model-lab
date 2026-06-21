import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Token, TokenEvent, TokenFeature
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.token_state import TokenTradeState, aggregate_trades

logger = logging.getLogger(__name__)

FEATURE_WINDOWS = (5, 15, 30, 60, 300)

# Each signal group contributes to data completeness when its data is present.
# Weights sum to 1.0; the creator-history group is always available (we hold the
# token row), so a token with no trades scores 0.25 — matching the structural-only
# baseline in ``structural_feature_payload``.
SIGNAL_WEIGHTS = {
    "creator_history": 0.25,
    "trade_flow": 0.25,
    "holder_distribution": 0.20,
    "market_dynamics": 0.15,
    "bonding_curve": 0.15,
}
SIGNAL_LABELS = {
    "creator_history": "creator history",
    "trade_flow": "buy/sell flow",
    "holder_distribution": "holder concentration",
    "market_dynamics": "market cap dynamics",
    "bonding_curve": "bonding curve progress",
}
# Signals that require Phase 3 wallet intelligence and are not yet computable.
UNAVAILABLE_ADVANCED_SIGNALS = (
    "smart wallet involvement",
    "wallet cluster concentration",
)


def structural_feature_payload(
    token: Token,
    creator_prior_launches: int,
    creator_prior_graduates: int,
    generation_mode: str,
) -> dict[str, Any]:
    market_cap = token.initial_market_cap_sol
    return {
        "creator_prior_launches": creator_prior_launches,
        "creator_prior_graduates": creator_prior_graduates,
        "initial_market_cap_sol": (
            float(market_cap) if isinstance(market_cap, Decimal) else market_cap
        ),
        "metadata_present": bool(token.metadata_uri),
        "name_present": bool(token.name),
        "symbol_present": bool(token.symbol),
        "data_completeness": 0.25,
        "generation_mode": generation_mode,
        "missing_signals": [
            "unique holders",
            "buy/sell flow",
            "SOL volume",
            "holder concentration",
            "bonding curve progress",
            "smart wallet involvement",
            "wallet cluster concentration",
        ],
    }


def build_feature_payload(
    token: Token,
    creator_prior_launches: int,
    creator_prior_graduates: int,
    generation_mode: str,
    trade_state: TokenTradeState,
) -> dict[str, Any]:
    """Merge structural signals with trade-derived aggregates.

    Data completeness rises as more signal groups become available, so the
    downstream model and screening can distinguish a token observed only at
    launch from one with a window of real trade activity.
    """
    market_cap = token.initial_market_cap_sol
    payload: dict[str, Any] = {
        "creator_prior_launches": creator_prior_launches,
        "creator_prior_graduates": creator_prior_graduates,
        "initial_market_cap_sol": (
            float(market_cap) if isinstance(market_cap, Decimal) else market_cap
        ),
        "metadata_present": bool(token.metadata_uri),
        "name_present": bool(token.name),
        "symbol_present": bool(token.symbol),
        "generation_mode": generation_mode,
        **trade_state.as_features(),
    }

    present = {"creator_history"}
    if trade_state.trade_count > 0:
        present.add("trade_flow")
    if trade_state.unique_wallets > 0:
        present.add("holder_distribution")
    if trade_state.latest_market_cap_sol is not None:
        present.add("market_dynamics")
    if trade_state.latest_bonding_curve_progress is not None:
        present.add("bonding_curve")

    payload["data_completeness"] = round(
        sum(SIGNAL_WEIGHTS[group] for group in present), 2
    )
    payload["signals_present"] = sorted(present)
    payload["missing_signals"] = [
        SIGNAL_LABELS[group] for group in SIGNAL_WEIGHTS if group not in present
    ] + list(UNAVAILABLE_ADVANCED_SIGNALS)
    return payload


async def generate_due_feature_rows(
    session: AsyncSession,
    now: Optional[datetime] = None,
    generation_mode: str = "live",
) -> int:
    current_time = now or datetime.now(timezone.utc)
    token_result = await session.execute(select(Token).order_by(Token.first_seen_at.asc()))
    tokens = token_result.scalars().all()
    existing_result = await session.execute(
        select(TokenFeature.mint, TokenFeature.feature_window_seconds)
    )
    existing = {(row.mint, row.feature_window_seconds) for row in existing_result.all()}

    # Group launches by creator once (avoids an O(n^2) scan per token).
    tokens_by_creator: dict[Optional[str], list[Token]] = defaultdict(list)
    for token in tokens:
        tokens_by_creator[token.creator_wallet].append(token)

    # Only tokens with a due, not-yet-computed window need trade data. This keeps
    # each cycle cheap: we never load the full (now huge) trade table into memory.
    due_by_mint: dict[str, list[tuple[Token, int, datetime]]] = defaultdict(list)
    for token in tokens:
        for window in FEATURE_WINDOWS:
            snapshot_time = token.first_seen_at + timedelta(seconds=window)
            if snapshot_time <= current_time and (token.mint, window) not in existing:
                due_by_mint[token.mint].append((token, window, snapshot_time))
    if not due_by_mint:
        return 0

    trades_by_mint: dict[str, list[TokenEvent]] = defaultdict(list)
    trade_result = await session.execute(
        select(TokenEvent)
        .where(
            TokenEvent.event_type == EventType.TRADE.value,
            TokenEvent.mint.in_(list(due_by_mint.keys())),
        )
        .order_by(TokenEvent.mint, TokenEvent.event_timestamp.asc())
    )
    for trade in trade_result.scalars().all():
        if trade.mint:
            trades_by_mint[trade.mint].append(trade)

    created = 0
    for index, (mint, items) in enumerate(due_by_mint.items()):
        owner = items[0][0]
        creator_history = [
            candidate
            for candidate in tokens_by_creator.get(owner.creator_wallet, [])
            if candidate.first_seen_at < owner.first_seen_at
        ]
        prior_launches = len(creator_history)
        token_trades = trades_by_mint.get(mint, [])

        for token, window, snapshot_time in items:
            prior_graduates = sum(
                1
                for candidate in creator_history
                if candidate.migrated
                and candidate.migrated_at
                and candidate.migrated_at <= snapshot_time
            )
            trade_state = aggregate_trades(
                token_trades,
                creator_wallet=token.creator_wallet,
                initial_market_cap_sol=token.initial_market_cap_sol,
                as_of=snapshot_time,
            )
            session.add(
                TokenFeature(
                    mint=token.mint,
                    feature_window_seconds=window,
                    computed_at=snapshot_time,
                    features=build_feature_payload(
                        token,
                        creator_prior_launches=prior_launches,
                        creator_prior_graduates=prior_graduates,
                        generation_mode=generation_mode,
                        trade_state=trade_state,
                    ),
                    model_version="enriched_v1" if trade_state.has_trades else "structural_v0",
                )
            )
            created += 1
        # Yield so a large backfill never starves the event loop.
        if index % 50 == 0:
            await asyncio.sleep(0)

    if created:
        await session.commit()
        logger.info("generated %d due feature rows", created)
    return created


async def run_feature_scheduler(database: Database, interval_seconds: float = 5) -> None:
    while True:
        try:
            async with database.sessions() as session:
                await generate_due_feature_rows(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("feature scheduler iteration failed")
        await asyncio.sleep(interval_seconds)
