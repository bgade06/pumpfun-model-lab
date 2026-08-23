"""Materialize mutable lifetime outcomes from observed token history.

Run-specific fixed-horizon targets live in ``experiments.dataset``;
``Outcome.graduated`` remains a mutable lifetime fact.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Outcome, Token, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.token_state import _decimal, _event_time, _side

logger = logging.getLogger(__name__)

DEFAULT_GRADUATION_HORIZON_SECONDS = 21600.0  # 6 hours
# Creator selling within this window of launch is treated as an early dev exit.
DEV_SELL_EARLY_WINDOW_SECONDS = 300
# A peak-to-trough collapse at or beyond this fraction is labeled a rug.
RUG_DRAWDOWN_THRESHOLD = Decimal("0.85")


@dataclass(frozen=True)
class OutcomeLabels:
    graduated: bool
    graduated_at: Optional[datetime]
    peak_market_cap_sol: Optional[Decimal]
    peak_time: Optional[datetime]
    rugged: Optional[bool]
    dev_sold_early: Optional[bool]
    max_drawdown: Optional[Decimal]
    return_2x: Optional[bool]
    return_5x: Optional[bool]
    return_10x: Optional[bool]
    label_finalized_at: datetime


def compute_outcome_labels(
    token: Any,
    events: list[Any],
    *,
    now: datetime,
    horizon_seconds: float = DEFAULT_GRADUATION_HORIZON_SECONDS,
) -> Optional[OutcomeLabels]:
    """Compute labels for a token, or ``None`` if it is not yet finalizable.

    Rich labels finalize only after the observation horizon. Migration ingestion
    records graduation immediately, while this function waits so later price and
    trade observations can contribute to drawdown and return labels.
    """
    migrated = bool(getattr(token, "migrated", False))
    age_seconds = (now - token.first_seen_at).total_seconds()
    if age_seconds < horizon_seconds:
        return None

    graduated_at = getattr(token, "migrated_at", None) if migrated else None
    evidence_cutoff = token.first_seen_at + timedelta(seconds=horizon_seconds)

    # Market-cap series: the launch value plus any later observation that carries
    # a market cap. We need a post-launch point to say anything about movement.
    initial = _decimal(token.initial_market_cap_sol) if token.initial_market_cap_sol else None
    series: list[tuple[datetime, Decimal]] = []
    if initial is not None and initial > 0:
        series.append((token.first_seen_at, initial))

    observed_trades = False
    creator_sold_early = False
    creator_wallet = getattr(token, "creator_wallet", None)
    for event in events:
        timestamp = _event_time(event)
        if timestamp is None or timestamp > evidence_cutoff:
            continue
        market_cap = getattr(event, "market_cap_sol", None)
        if market_cap is not None:
            series.append((timestamp, _decimal(market_cap)))

        side = _side(event)
        if side in {"buy", "sell"}:
            observed_trades = True
            if (
                side == "sell"
                and creator_wallet
                and getattr(event, "wallet", None) == creator_wallet
                and (timestamp - token.first_seen_at).total_seconds()
                <= DEV_SELL_EARLY_WINDOW_SECONDS
            ):
                creator_sold_early = True

    peak_market_cap: Optional[Decimal] = None
    peak_time: Optional[datetime] = None
    max_drawdown: Optional[Decimal] = None
    return_2x = return_5x = return_10x = None
    rugged: Optional[bool] = None

    # Only emit movement-based labels when we have a real post-launch observation.
    has_movement = len(series) >= 2
    if has_movement:
        series.sort(key=lambda point: point[0])
        peak_time, peak_market_cap = max(series, key=lambda point: point[1])

        running_peak = series[0][1]
        worst = Decimal(0)
        for _, value in series:
            running_peak = max(running_peak, value)
            if running_peak > 0:
                worst = max(worst, (running_peak - value) / running_peak)
        max_drawdown = worst
        rugged = worst >= RUG_DRAWDOWN_THRESHOLD

        if initial and initial > 0 and peak_market_cap is not None:
            multiple = peak_market_cap / initial
            return_2x = multiple >= 2
            return_5x = multiple >= 5
            return_10x = multiple >= 10

    return OutcomeLabels(
        graduated=migrated,
        graduated_at=graduated_at,
        peak_market_cap_sol=peak_market_cap,
        peak_time=peak_time,
        rugged=rugged,
        dev_sold_early=creator_sold_early if observed_trades else None,
        max_drawdown=max_drawdown,
        return_2x=return_2x,
        return_5x=return_5x,
        return_10x=return_10x,
        label_finalized_at=now,
    )


async def finalize_due_outcomes(
    session: AsyncSession,
    now: Optional[datetime] = None,
    horizon_seconds: float = DEFAULT_GRADUATION_HORIZON_SECONDS,
) -> int:
    """Create or enrich every finalizable outcome.

    Migration ingestion writes a provisional positive outcome immediately so
    graduation-dependent consumers do not wait for the scheduler. Such rows
    have ``label_finalized_at = NULL`` until this function derives their rich
    labels from stored events. Mature negative rows are created and finalized
    in this function and are not selected again.
    """
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(seconds=horizon_seconds)

    # Fetch mature tokens without an outcome plus mature migrated tokens whose
    # ingestion-created positive outcome is provisional. The maturity predicate
    # prevents repeatedly revisiting a new migration before rich labels are due.
    candidate_result = await session.execute(
        select(Token)
        .outerjoin(Outcome, Outcome.mint == Token.mint)
        .where(
            or_(
                Outcome.mint.is_(None),
                and_(
                    Token.migrated.is_(True),
                    Outcome.label_finalized_at.is_(None),
                ),
            ),
            Token.first_seen_at <= cutoff,
        )
        # Migration upserts lock the same token row first. This prevents a stale
        # negative finalization from overwriting a concurrently observed migration.
        .with_for_update(of=Token)
    )
    candidates = list(candidate_result.scalars().all())
    if not candidates:
        return 0

    mints = [token.mint for token in candidates]
    events_by_mint: dict[str, list[TokenEvent]] = {}
    event_result = await session.execute(
        select(TokenEvent)
        .where(TokenEvent.mint.in_(mints))
        .order_by(TokenEvent.event_timestamp.asc())
    )
    for event in event_result.scalars().all():
        if event.mint:
            events_by_mint.setdefault(event.mint, []).append(event)

    finalized = 0
    for token in candidates:
        labels = compute_outcome_labels(
            token,
            events_by_mint.get(token.mint, []),
            now=current_time,
            horizon_seconds=horizon_seconds,
        )
        if labels is None:
            continue
        statement = insert(Outcome).values(mint=token.mint, **_label_values(labels))
        statement = statement.on_conflict_do_update(
            index_elements=[Outcome.mint], set_=_label_values(labels)
        )
        await session.execute(statement)
        finalized += 1

    if finalized:
        await session.commit()
        logger.info("finalized %d outcome labels", finalized)
    return finalized


def _label_values(labels: OutcomeLabels) -> dict[str, Any]:
    return {
        "graduated": labels.graduated,
        "graduated_at": labels.graduated_at,
        "peak_market_cap_sol": labels.peak_market_cap_sol,
        "peak_time": labels.peak_time,
        "rugged": labels.rugged,
        "dev_sold_early": labels.dev_sold_early,
        "max_drawdown": labels.max_drawdown,
        "return_2x": labels.return_2x,
        "return_5x": labels.return_5x,
        "return_10x": labels.return_10x,
        "label_finalized_at": labels.label_finalized_at,
    }


async def run_outcome_scheduler(
    database: Database,
    horizon_seconds: float = DEFAULT_GRADUATION_HORIZON_SECONDS,
    interval_seconds: float = 30,
) -> None:
    while True:
        try:
            async with database.sessions() as session:
                await finalize_due_outcomes(session, horizon_seconds=horizon_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("outcome scheduler iteration failed")
        await asyncio.sleep(interval_seconds)
