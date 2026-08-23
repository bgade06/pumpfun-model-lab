"""Materialize reusable live feature snapshots from observed events.

Training datasets reconstruct causal rows directly from frozen raw events.
"""

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Token, TokenEvent, TokenFeature
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType, deduplicate_events
from pumpfun_intelligence.feature_catalog import (
    ENRICHED_ROW_VERSION,
    FEATURE_WINDOWS,
    LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION,
    STRUCTURAL_ROW_VERSION,
)
from pumpfun_intelligence.token_state import TokenTradeState, aggregate_trades

logger = logging.getLogger(__name__)

FEATURE_MATERIALIZATION_BATCH_SIZE = 500
MAX_FEATURE_MATERIALIZATION_BATCH_SIZE = 10_000

# Each signal group contributes to completeness only when its source data is present.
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


def structural_feature_payload(
    token: Token,
    creator_prior_launches: int,
    creator_prior_graduates: int,
    generation_mode: str,
) -> dict[str, Any]:
    market_cap = token.initial_market_cap_sol
    creator_available = bool(token.creator_wallet)
    return {
        "creator_prior_launches": creator_prior_launches if creator_available else None,
        "creator_prior_graduates": creator_prior_graduates if creator_available else None,
        "initial_market_cap_sol": (
            float(market_cap) if isinstance(market_cap, Decimal) else market_cap
        ),
        "metadata_present": bool(token.metadata_uri),
        "name_present": bool(token.name),
        "symbol_present": bool(token.symbol),
        "data_completeness": 0.25 if creator_available else 0.0,
        "generation_mode": generation_mode,
        "missing_signals": ([] if creator_available else ["creator history"])
        + [
            "unique holders",
            "buy/sell flow",
            "SOL volume",
            "holder concentration",
            "bonding curve progress",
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

    Data completeness distinguishes launch-only evidence from captured trade activity.
    """
    market_cap = token.initial_market_cap_sol
    creator_available = bool(token.creator_wallet)
    payload: dict[str, Any] = {
        "creator_prior_launches": creator_prior_launches if creator_available else None,
        "creator_prior_graduates": creator_prior_graduates if creator_available else None,
        "initial_market_cap_sol": (
            float(market_cap) if isinstance(market_cap, Decimal) else market_cap
        ),
        "metadata_present": bool(token.metadata_uri),
        "name_present": bool(token.name),
        "symbol_present": bool(token.symbol),
        "generation_mode": generation_mode,
        **trade_state.as_features(),
    }

    present = {"creator_history"} if creator_available else set()
    if trade_state.trade_count > 0:
        present.add("trade_flow")
    if trade_state.unique_wallets > 0:
        present.add("holder_distribution")
    if trade_state.latest_market_cap_sol is not None:
        present.add("market_dynamics")
    if trade_state.latest_bonding_curve_progress is not None:
        present.add("bonding_curve")

    payload["data_completeness"] = round(sum(SIGNAL_WEIGHTS[group] for group in present), 2)
    payload["signals_present"] = sorted(present)
    payload["missing_signals"] = [
        SIGNAL_LABELS[group] for group in SIGNAL_WEIGHTS if group not in present
    ]
    return payload


async def generate_due_feature_rows(
    session: AsyncSession,
    now: Optional[datetime] = None,
    generation_mode: str = "live",
    batch_size: int = FEATURE_MATERIALIZATION_BATCH_SIZE,
) -> int:
    """Materialize one bounded batch so historical data cannot delay live ingestion."""
    if not 1 <= batch_size <= MAX_FEATURE_MATERIALIZATION_BATCH_SIZE:
        raise ValueError(
            f"batch_size must be between 1 and {MAX_FEATURE_MATERIALIZATION_BATCH_SIZE}"
        )
    current_time = now or datetime.now(timezone.utc)
    due_predicates = [
        and_(
            Token.first_seen_at <= current_time - timedelta(seconds=window),
            ~exists().where(
                TokenFeature.mint == Token.mint,
                TokenFeature.feature_window_seconds == window,
                TokenFeature.feature_schema_version == LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION,
            ),
        )
        for window in FEATURE_WINDOWS
    ]
    token_result = await session.execute(
        select(Token)
        .where(or_(*due_predicates))
        .order_by(Token.first_seen_at.desc(), Token.mint)
        .limit(batch_size)
    )
    tokens = list(token_result.scalars().all())
    if not tokens:
        return 0

    batch_mints = [token.mint for token in tokens]
    existing_result = await session.execute(
        select(
            TokenFeature.mint,
            TokenFeature.feature_window_seconds,
            TokenFeature.feature_schema_version,
        ).where(
            TokenFeature.mint.in_(batch_mints),
            TokenFeature.feature_schema_version == LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION,
        )
    )
    existing = {
        (
            row.mint,
            row.feature_window_seconds,
            row.feature_schema_version,
        )
        for row in existing_result.all()
    }

    tokens_by_creator: dict[Optional[str], list[Token]] = defaultdict(list)
    creator_wallets = {token.creator_wallet for token in tokens if token.creator_wallet}
    if creator_wallets:
        history_result = await session.execute(
            select(Token).where(
                Token.creator_wallet.in_(creator_wallets),
                Token.first_seen_at <= max(token.first_seen_at for token in tokens),
            )
        )
        for token in history_result.scalars().all():
            tokens_by_creator[token.creator_wallet].append(token)

    due_by_mint: dict[str, list[tuple[Token, int, datetime]]] = defaultdict(list)
    for token in tokens:
        for window in FEATURE_WINDOWS:
            snapshot_time = token.first_seen_at + timedelta(seconds=window)
            row_identity = (
                token.mint,
                window,
                LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION,
            )
            if snapshot_time <= current_time and row_identity not in existing:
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
        creator_history = (
            [
                candidate
                for candidate in tokens_by_creator.get(owner.creator_wallet, [])
                if candidate.first_seen_at < owner.first_seen_at
            ]
            if owner.creator_wallet
            else []
        )
        prior_launches = len(creator_history)
        token_trades = trades_by_mint.get(mint, [])

        for token, window, snapshot_time in items:
            eligible_trades = deduplicate_events(
                trade
                for trade in token_trades
                if trade.received_at <= snapshot_time
                and (trade.event_timestamp or trade.received_at) <= snapshot_time
            )
            source_event_ids = [trade.id for trade in eligible_trades]
            source_event_id_cutoff = max(source_event_ids, default=0)
            prior_graduates = sum(
                1
                for candidate in creator_history
                if candidate.migrated
                and candidate.migrated_at
                and candidate.migrated_at <= snapshot_time
            )
            trade_state = aggregate_trades(
                eligible_trades,
                creator_wallet=token.creator_wallet,
                initial_market_cap_sol=token.initial_market_cap_sol,
                as_of=snapshot_time,
                available_at=snapshot_time,
            )
            session.add(
                TokenFeature(
                    mint=token.mint,
                    feature_window_seconds=window,
                    computed_at=snapshot_time,
                    materialized_at=current_time,
                    features=build_feature_payload(
                        token,
                        creator_prior_launches=prior_launches,
                        creator_prior_graduates=prior_graduates,
                        generation_mode=generation_mode,
                        trade_state=trade_state,
                    ),
                    feature_schema_version=LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION,
                    feature_row_version=(
                        ENRICHED_ROW_VERSION if trade_state.has_trades else STRUCTURAL_ROW_VERSION
                    ),
                    source_event_id_cutoff=source_event_id_cutoff,
                    source_event_count=len(source_event_ids),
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
    """Continuously materialize due live feature snapshots."""

    while True:
        try:
            async with database.sessions() as session:
                await generate_due_feature_rows(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("feature scheduler iteration failed")
        await asyncio.sleep(interval_seconds)
