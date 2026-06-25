"""Paper-trading runtime: open positions on alpha alerts, monitor exits.

When a token clears the alpha alert bar we record a simulated entry (no real
money). A monitor loop then walks each open position's price series since entry,
applies the staged-exit / stop / trailing logic from ``paper_trading`` (reused),
and closes it out — building a track record so strategy expectancy can be judged.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.alpha import ALERT_MIN_ALPHA, compute_alpha_score
from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperTrade, Token, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.notifications import (
    format_entry_alert,
    format_exit_alert,
    send_telegram,
)
from pumpfun_intelligence.paper_trading import DEFAULT_CONFIG, PaperTradingConfig, simulate_position
from pumpfun_intelligence.screening import assess_structural_risk
from pumpfun_intelligence.token_state import aggregate_trades
from pumpfun_intelligence.wallets import score_creator_wallet

logger = logging.getLogger(__name__)

ENTRY_LOOKBACK_MINUTES = 30
MAX_HOLD_SECONDS = 7200  # 2h, then force-close the remainder at the last price


def _f(value: Any) -> Optional[float]:
    return float(value) if value is not None else None


async def open_due_paper_trades(
    session: AsyncSession,
    config: Optional[PaperTradingConfig] = None,
    now: Optional[datetime] = None,
    settings: Optional[Settings] = None,
) -> int:
    """Open a paper position for each recent alert-eligible token not already held."""
    config = config or DEFAULT_CONFIG
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=ENTRY_LOOKBACK_MINUTES)
    alerts: list[str] = []

    held = {row[0] for row in (await session.execute(select(PaperTrade.mint))).all()}
    candidates = [
        token
        for token in (
            await session.execute(select(Token).where(Token.first_seen_at >= cutoff))
        ).scalars().all()
        if token.mint not in held
    ]
    if not candidates:
        return 0

    creator_rows = (
        await session.execute(
            select(
                Token.creator_wallet,
                func.count(Token.mint).label("launch_count"),
                func.count().filter(Token.migrated.is_(True)).label("graduated_count"),
                func.min(Token.first_seen_at).label("first_seen_at"),
                func.max(Token.first_seen_at).label("last_seen_at"),
            )
            .where(Token.creator_wallet.is_not(None))
            .group_by(Token.creator_wallet)
        )
    ).all()
    creators = {row.creator_wallet: row for row in creator_rows}

    mints = [token.mint for token in candidates]
    trades_by_mint: dict[str, list[TokenEvent]] = {}
    for trade in (
        await session.execute(
            select(TokenEvent)
            .where(
                TokenEvent.mint.in_(mints),
                TokenEvent.event_type == EventType.TRADE.value,
            )
            .order_by(TokenEvent.event_timestamp.asc())
        )
    ).scalars().all():
        if trade.mint:
            trades_by_mint.setdefault(trade.mint, []).append(trade)

    opened = 0
    for token in candidates:
        creator = creators.get(token.creator_wallet)
        trades = trades_by_mint.get(token.mint, [])
        if creator is None or not trades:
            continue
        trade_state = aggregate_trades(
            trades,
            creator_wallet=token.creator_wallet,
            initial_market_cap_sol=token.initial_market_cap_sol,
        )
        span = (creator.last_seen_at - creator.first_seen_at).total_seconds()
        reputation = score_creator_wallet(
            launch_count=int(creator.launch_count),
            graduated_count=int(creator.graduated_count),
            activity_span_seconds=span,
        )
        risk = assess_structural_risk(
            creator_launch_count=int(creator.launch_count),
            creator_graduated_count=int(creator.graduated_count),
            identical_launch_count=1,
            creator_activity_span_seconds=span,
            trade_state=trade_state,
        )
        market_cap = trade_state.latest_market_cap_sol or token.initial_market_cap_sol
        alpha = compute_alpha_score(
            creator=reputation,
            trade_state=trade_state,
            structural_risk_score=risk.score,
            market_cap_sol=_f(market_cap),
            feed_healthy=True,
            alert_min_score=settings.alpha_alert_min_score if settings else ALERT_MIN_ALPHA,
        )
        if alpha.alert_eligible:
            session.add(
                PaperTrade(
                    mint=token.mint,
                    opened_at=now,
                    entry_market_cap_sol=market_cap,
                    entry_alpha_score=alpha.score,
                    position_sol=Decimal(str(config.max_position_sol)),
                    status="open",
                    fraction_sold=Decimal(0),
                    exits=[],
                    reasons=alpha.reasons,
                    updated_at=now,
                )
            )
            opened += 1
            logger.info("paper entry %s alpha=%s mc=%s", token.mint, alpha.score, market_cap)
            alerts.append(
                format_entry_alert(
                    name=token.name,
                    symbol=token.symbol,
                    mint=token.mint,
                    market_cap_sol=_f(market_cap),
                    alpha_score=alpha.score,
                    reasons=alpha.reasons,
                    warnings=alpha.warnings,
                )
            )

    if opened:
        await session.commit()
    if settings is not None:
        for text in alerts:
            await send_telegram(settings, text)
    return opened


async def monitor_paper_positions(
    session: AsyncSession,
    config: Optional[PaperTradingConfig] = None,
    now: Optional[datetime] = None,
    settings: Optional[Settings] = None,
) -> int:
    """Update each open position from its post-entry price series; close on exit."""
    config = config or DEFAULT_CONFIG
    now = now or datetime.now(timezone.utc)
    positions = (
        await session.execute(select(PaperTrade).where(PaperTrade.status == "open"))
    ).scalars().all()

    updated = 0
    just_closed: list[PaperTrade] = []
    for position in positions:
        if position.entry_market_cap_sol is None:
            continue
        rows = (
            await session.execute(
                select(TokenEvent.market_cap_sol)
                .where(
                    TokenEvent.mint == position.mint,
                    TokenEvent.event_type == EventType.TRADE.value,
                    TokenEvent.market_cap_sol.is_not(None),
                    TokenEvent.event_timestamp >= position.opened_at,
                )
                .order_by(TokenEvent.event_timestamp.asc())
            )
        ).all()
        series = [float(row[0]) for row in rows if row[0] is not None]
        if not series:
            continue

        max_hold = settings.paper_max_hold_seconds if settings else MAX_HOLD_SECONDS
        force = (now - position.opened_at).total_seconds() >= max_hold
        result = simulate_position(
            float(position.entry_market_cap_sol), series, config, force_close=force
        )
        position.fraction_sold = Decimal(str(result.fraction_sold))
        position.realized_pnl_sol = Decimal(str(result.realized_pnl_sol))
        position.realized_multiple = (
            Decimal(str(result.realized_multiple))
            if result.realized_multiple is not None
            else None
        )
        position.max_unrealized_multiple = Decimal(str(result.max_unrealized_multiple))
        position.max_drawdown = Decimal(str(result.max_drawdown))
        position.exits = result.exits
        position.updated_at = now
        if result.status != "open":
            position.status = "stopped" if result.status == "stopped" else "closed"
            position.closed_at = now
            just_closed.append(position)
        updated += 1

    if updated:
        await session.commit()
    if settings is not None:
        for position in just_closed:
            token = await session.get(Token, position.mint)
            await send_telegram(
                settings,
                format_exit_alert(
                    name=token.name if token else None,
                    symbol=token.symbol if token else None,
                    mint=position.mint,
                    status=position.status,
                    realized_multiple=_f(position.realized_multiple),
                    realized_pnl_sol=_f(position.realized_pnl_sol) or 0.0,
                ),
            )
    return updated


async def run_paper_trading_scheduler(
    database: Database,
    config: Optional[PaperTradingConfig] = None,
    settings: Optional[Settings] = None,
    interval_seconds: float = 20,
) -> None:
    config = config or DEFAULT_CONFIG
    while True:
        try:
            async with database.sessions() as session:
                await open_due_paper_trades(session, config, settings=settings)
            async with database.sessions() as session:
                await monitor_paper_positions(session, config, settings=settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("paper trading cycle failed")
        await asyncio.sleep(interval_seconds)
