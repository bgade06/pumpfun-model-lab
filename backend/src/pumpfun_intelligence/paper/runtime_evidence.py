"""Causal feature, quote, feed-health, and portfolio evidence for paper decisions."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import (
    IngestionCoverage,
    PaperAccount,
    PaperCashLedgerEntry,
    PaperEquitySnapshot,
    PaperPosition,
    TokenEvent,
)
from pumpfun_intelligence.events import EventType, deduplicate_events
from pumpfun_intelligence.experiments.dataset import LaunchSource
from pumpfun_intelligence.feature_engine import build_feature_payload
from pumpfun_intelligence.ingestion.coverage import (
    PUMPPORTAL_LIFECYCLE_STREAM,
    PUMPPORTAL_SOURCE,
)
from pumpfun_intelligence.paper.deployment import DataHealthState, PortfolioRiskState
from pumpfun_intelligence.paper.execution import IndicativeQuote
from pumpfun_intelligence.paper.ledger import ledger_decimal
from pumpfun_intelligence.token_state import aggregate_trades

FIXED_TOKEN_SUPPLY = Decimal("1000000000")


@dataclass(frozen=True, slots=True)
class ForwardFeatureEvidence:
    feature_values: dict[str, Any]
    model_inputs: dict[str, Any]
    missing_feature_keys: list[str]
    data_completeness: Decimal
    source_event_ids: list[int]

    @property
    def source_event_id_cutoff(self) -> int:
        return max(self.source_event_ids, default=0)


async def reconstruct_forward_features(
    session: AsyncSession,
    *,
    launch: TokenEvent,
    observation_at: datetime,
    selected_feature_keys: list[str],
) -> ForwardFeatureEvidence:
    """Apply the same causal aggregation used by historical dataset rows."""
    if launch.mint is None:
        raise ValueError("paper candidates require a mint")
    trades = list(
        (
            await session.scalars(
                select(TokenEvent)
                .where(
                    TokenEvent.mint == launch.mint,
                    TokenEvent.event_type == EventType.TRADE.value,
                    TokenEvent.received_at <= observation_at,
                    or_(
                        TokenEvent.event_timestamp.is_(None),
                        TokenEvent.event_timestamp <= observation_at,
                    ),
                )
                .order_by(TokenEvent.id)
            )
        ).all()
    )
    trades = deduplicate_events(trades)

    prior_launches: list[TokenEvent] = []
    if launch.creator_wallet:
        possible = list(
            (
                await session.scalars(
                    select(TokenEvent)
                    .where(
                        TokenEvent.event_type == EventType.NEW_TOKEN.value,
                        TokenEvent.creator_wallet == launch.creator_wallet,
                        TokenEvent.received_at < launch.received_at,
                        TokenEvent.mint.is_not(None),
                    )
                    .order_by(TokenEvent.received_at, TokenEvent.id)
                )
            ).all()
        )
        seen_mints: set[str] = set()
        for event in possible:
            if event.mint and event.mint not in seen_mints:
                prior_launches.append(event)
                seen_mints.add(event.mint)

    migrations: list[TokenEvent] = []
    prior_mints = [event.mint for event in prior_launches if event.mint]
    if prior_mints:
        migrations = list(
            (
                await session.scalars(
                    select(TokenEvent)
                    .where(
                        TokenEvent.mint.in_(prior_mints),
                        TokenEvent.event_type == EventType.MIGRATION.value,
                        TokenEvent.received_at <= observation_at,
                        or_(
                            TokenEvent.event_timestamp.is_(None),
                            TokenEvent.event_timestamp <= observation_at,
                        ),
                    )
                    .order_by(TokenEvent.id)
                )
            ).all()
        )
        migrations = deduplicate_events(migrations)
    graduated_mints = {event.mint for event in migrations if event.mint}

    subject = LaunchSource(
        id=launch.id,
        mint=launch.mint,
        provider_launched_at=launch.event_timestamp,
        observed_at=launch.received_at,
        creator_wallet=launch.creator_wallet,
        name=launch.token_name,
        symbol=launch.token_symbol,
        metadata_uri=launch.metadata_uri,
        initial_market_cap_sol=launch.market_cap_sol,
    )
    trade_state = aggregate_trades(
        trades,
        creator_wallet=launch.creator_wallet,
        initial_market_cap_sol=launch.market_cap_sol,
        as_of=observation_at,
        available_at=observation_at,
    )
    values = build_feature_payload(
        subject,
        creator_prior_launches=len(prior_launches),
        creator_prior_graduates=len(graduated_mints),
        generation_mode="paper_forward",
        trade_state=trade_state,
    )
    model_inputs = {key: values.get(key) for key in selected_feature_keys}
    source_ids = sorted(
        {
            launch.id,
            *(event.id for event in trades),
            *(event.id for event in prior_launches),
            *(event.id for event in migrations),
        }
    )
    return ForwardFeatureEvidence(
        feature_values=values,
        model_inputs=model_inputs,
        missing_feature_keys=sorted(key for key, value in model_inputs.items() if value is None),
        data_completeness=Decimal(str(values["data_completeness"])),
        source_event_ids=source_ids,
    )


async def first_execution_quote(
    session: AsyncSession,
    *,
    mint: str,
    eligible_at: datetime,
    observed_by: datetime,
) -> IndicativeQuote | None:
    """Use the first positive market-cap observation after simulated latency."""
    event = await session.scalar(
        select(TokenEvent)
        .where(
            TokenEvent.mint == mint,
            TokenEvent.market_cap_sol.is_not(None),
            TokenEvent.market_cap_sol > 0,
            TokenEvent.received_at >= eligible_at,
            TokenEvent.received_at <= observed_by,
        )
        .order_by(TokenEvent.received_at, TokenEvent.id)
        .limit(1)
    )
    return quote_from_event(event) if event is not None else None


def quote_from_event(event: TokenEvent) -> IndicativeQuote:
    if event.mint is None or event.market_cap_sol is None or event.market_cap_sol <= 0:
        raise ValueError("a paper quote requires a positive market cap and mint")
    return IndicativeQuote(
        mint=event.mint,
        reference_price_sol=ledger_decimal(
            event.market_cap_sol / FIXED_TOKEN_SUPPLY,
            field="reference_price_sol",
        ),
        observed_at=event.received_at,
        source_event_id=event.id,
    )


async def current_data_health(
    session: AsyncSession,
    *,
    launch_observed_at: datetime,
    now: datetime,
    max_staleness: timedelta,
) -> DataHealthState:
    coverage = await session.scalar(
        select(IngestionCoverage)
        .where(
            IngestionCoverage.source == PUMPPORTAL_SOURCE,
            IngestionCoverage.stream == PUMPPORTAL_LIFECYCLE_STREAM,
            IngestionCoverage.disconnected_at.is_(None),
        )
        .order_by(IngestionCoverage.connected_at.desc())
        .limit(1)
    )
    healthy = bool(
        coverage
        and coverage.connected_at <= launch_observed_at
        and coverage.last_heartbeat_at <= now
        and now - coverage.last_heartbeat_at <= max_staleness
    )
    evidence = {
        "source": PUMPPORTAL_SOURCE,
        "stream": PUMPPORTAL_LIFECYCLE_STREAM,
        "max_staleness_seconds": int(max_staleness.total_seconds()),
        "coverage_id": coverage.id if coverage else None,
        "connected_at": coverage.connected_at.isoformat() if coverage else None,
        "last_heartbeat_at": coverage.last_heartbeat_at.isoformat() if coverage else None,
        "checked_at": now.isoformat(),
    }
    return DataHealthState(healthy=healthy, evidence=evidence)


async def current_portfolio_risk(
    session: AsyncSession,
    *,
    paper_run_id,
    mint: str,
    now: datetime,
) -> PortfolioRiskState:
    account = await session.scalar(
        select(PaperAccount).where(PaperAccount.paper_run_id == paper_run_id)
    )
    if account is None:
        raise ValueError("paper run has no account")
    cash = ledger_decimal(
        await session.scalar(
            select(func.coalesce(func.sum(PaperCashLedgerEntry.amount_sol), 0)).where(
                PaperCashLedgerEntry.paper_account_id == account.id
            )
        ),
        field="cash_balance_sol",
    )
    open_positions = list(
        (
            await session.scalars(
                select(PaperPosition).where(
                    PaperPosition.paper_run_id == paper_run_id,
                    PaperPosition.status == "open",
                )
            )
        ).all()
    )
    latest = await session.scalar(
        select(PaperEquitySnapshot)
        .where(PaperEquitySnapshot.paper_run_id == paper_run_id)
        .order_by(PaperEquitySnapshot.sequence.desc())
        .limit(1)
    )
    fallback_exposure = sum(
        (position.total_cost_basis_sol for position in open_positions),
        Decimal(0),
    )
    exposure = ledger_decimal(
        latest.gross_exposure_sol if latest else fallback_exposure,
        field="gross_exposure_sol",
    )
    current_equity = latest.equity_sol if latest else cash + exposure
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    opening = await session.scalar(
        select(PaperEquitySnapshot)
        .where(
            PaperEquitySnapshot.paper_run_id == paper_run_id,
            PaperEquitySnapshot.observed_at >= day_start,
            PaperEquitySnapshot.observed_at <= now,
        )
        .order_by(PaperEquitySnapshot.observed_at, PaperEquitySnapshot.sequence)
        .limit(1)
    )
    opening_equity = opening.equity_sol if opening else account.initial_cash_sol
    daily_loss = ledger_decimal(
        max(Decimal(0), opening_equity - current_equity),
        field="daily_loss_sol",
    )
    return PortfolioRiskState(
        cash_balance_sol=cash,
        gross_exposure_sol=exposure,
        open_position_count=len(open_positions),
        daily_loss_sol=daily_loss,
        mint_already_open=any(position.mint == mint for position in open_positions),
    )
