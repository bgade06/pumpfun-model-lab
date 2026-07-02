import asyncio
import json
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import case, distinct, func, select

from pumpfun_intelligence.alpha import compute_alpha_score
from pumpfun_intelligence.db.models import (
    ModelEvaluation,
    Outcome,
    PaperTrade,
    Token,
    TokenEvent,
    TokenFeature,
)
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.modeling import (
    build_training_rows,
    dataset_readiness,
    train_and_evaluate_graduation_model,
)
from pumpfun_intelligence.paper_trading import DEFAULT_CONFIG, expectancy_by_alpha_bucket
from pumpfun_intelligence.screening import assess_structural_risk
from pumpfun_intelligence.token_state import aggregate_trades, compute_live_token_state
from pumpfun_intelligence.wallets import score_creator_wallet, score_trader_wallet

# A buy this soon after a token's first sighting counts as an "early entry".
TRADER_EARLY_WINDOW_SECONDS = 60
# Trader scoring only looks at recent activity: keeps the group-by bounded as the
# trade table grows, and reflects a wallet's *current* behavior.
TRADER_LOOKBACK = timedelta(days=7)

# Training the baseline is cheap but not free; cache the evaluation briefly so the
# auto-refreshing dashboard does not retrain on every poll.
_MODEL_EVAL_TTL_SECONDS = 60
_SOL_PRICE_TTL_SECONDS = 120


async def _sol_usd_price(state) -> Optional[float]:
    """Cached SOL/USD spot (Coinbase — works from US IPs, unlike Binance)."""
    now = datetime.now(timezone.utc)
    cached = getattr(state, "sol_price_cache", None)
    if cached and (now - cached["at"]).total_seconds() < _SOL_PRICE_TTL_SECONDS:
        return cached["usd"]

    def _fetch() -> float:
        url = "https://api.coinbase.com/v2/prices/SOL-USD/spot"
        with urllib.request.urlopen(url, timeout=8) as response:
            return float(json.loads(response.read())["data"]["amount"])

    try:
        price = await asyncio.to_thread(_fetch)
    except Exception:
        price = cached["usd"] if cached else None
    state.sol_price_cache = {"at": now, "usd": price}
    return price

router = APIRouter()


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness(request: Request, response: Response) -> dict[str, object]:
    database_ok = await request.app.state.database.ping()
    ingestion_enabled = request.app.state.settings.ingestion_enabled
    feed_ok = request.app.state.feed_health.connected if ingestion_enabled else True
    ready = database_ok and feed_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if ready else "not_ready",
        "database": database_ok,
        "feed": feed_ok,
        "ingestion_enabled": ingestion_enabled,
    }


@router.get("/feed/status")
async def feed_status(request: Request) -> dict[str, object]:
    return request.app.state.feed_health.snapshot()


@router.get("/feed/rpc")
async def rpc_feed_status(request: Request) -> dict[str, object]:
    return request.app.state.rpc_feed_health.snapshot()


@router.get("/dashboard/summary")
async def dashboard_summary(request: Request) -> dict[str, object]:
    one_minute_ago = datetime.now(timezone.utc) - timedelta(minutes=1)
    async with request.app.state.database.sessions() as session:
        token_count = await session.scalar(select(func.count()).select_from(Token))
        event_count = await session.scalar(select(func.count()).select_from(TokenEvent))
        migrated_count = await session.scalar(
            select(func.count()).select_from(Token).where(Token.migrated.is_(True))
        )
        events_last_minute = await session.scalar(
            select(func.count())
            .select_from(TokenEvent)
            .where(TokenEvent.received_at >= one_minute_ago)
        )

    health = request.app.state.feed_health
    return {
        "tokens": token_count or 0,
        "events": event_count or 0,
        "migrated_tokens": migrated_count or 0,
        "events_per_minute": events_last_minute or 0,
        "feed_connected": health.connected,
        "last_event_at": health.last_event_at,
        "ingestion_enabled": request.app.state.settings.ingestion_enabled,
        "trading_mode": request.app.state.settings.trading_mode,
    }


@router.get("/tokens")
async def list_tokens(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, object]]:
    async with request.app.state.database.sessions() as session:
        result = await session.execute(
            select(Token).order_by(Token.first_seen_at.desc()).limit(limit)
        )
        tokens = result.scalars().all()

    return [
        {
            "mint": token.mint,
            "name": token.name,
            "symbol": token.symbol,
            "creator_wallet": token.creator_wallet,
            "first_seen_at": token.first_seen_at,
            "initial_market_cap_sol": token.initial_market_cap_sol,
            "status": token.current_status,
            "migrated": token.migrated,
            "migrated_at": token.migrated_at,
            "amm_pool": token.amm_pool,
        }
        for token in tokens
    ]


@router.get("/tokens/{mint}")
async def token_detail(request: Request, mint: str) -> dict[str, object]:
    async with request.app.state.database.sessions() as session:
        token = await session.get(Token, mint)
        if token is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")

        result = await session.execute(
            select(TokenEvent)
            .where(TokenEvent.mint == mint)
            .order_by(TokenEvent.received_at.desc())
            .limit(50)
        )
        events = result.scalars().all()

    return {
        "mint": token.mint,
        "name": token.name,
        "symbol": token.symbol,
        "creator_wallet": token.creator_wallet,
        "metadata_uri": token.metadata_uri,
        "bonding_curve_address": token.bonding_curve_address,
        "first_seen_at": token.first_seen_at,
        "initial_market_cap_sol": token.initial_market_cap_sol,
        "status": token.current_status,
        "migrated": token.migrated,
        "migrated_at": token.migrated_at,
        "amm_pool": token.amm_pool,
        "events": [
            {
                "event_type": event.event_type,
                "side": event.side,
                "wallet": event.wallet,
                "sol_amount": event.sol_amount,
                "market_cap_sol": event.market_cap_sol,
                "tx_signature": event.tx_signature,
                "event_timestamp": event.event_timestamp,
                "received_at": event.received_at,
                "source": event.source,
            }
            for event in events
        ],
    }


@router.get("/tokens/{mint}/state")
async def token_state(request: Request, mint: str) -> dict[str, object]:
    async with request.app.state.database.sessions() as session:
        token = await session.get(Token, mint)
        if token is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
        state = await compute_live_token_state(session, token)

    return {
        "mint": token.mint,
        "name": token.name,
        "symbol": token.symbol,
        "status": token.current_status,
        "migrated": token.migrated,
        "initial_market_cap_sol": token.initial_market_cap_sol,
        "last_trade_at": state.last_trade_at,
        **state.as_features(),
    }


@router.get("/tokens/{mint}/traders")
async def token_traders(request: Request, mint: str) -> dict[str, object]:
    """Who is trading this token, and are they smart money or snipers?"""
    async with request.app.state.database.sessions() as session:
        if await session.get(Token, mint) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
        wallet_rows = await session.execute(
            select(distinct(TokenEvent.wallet)).where(
                TokenEvent.mint == mint,
                TokenEvent.event_type == "trade",
                TokenEvent.wallet.is_not(None),
            )
        )
        wallets = [row[0] for row in wallet_rows.all()]
        profiles = await _trader_profiles(session, wallets=wallets, min_tokens=1, limit=500)

    smart = sum(1 for p in profiles if p["band"] in ("smart_money", "profitable"))
    snipers = sum(1 for p in profiles if p["band"] == "dumper")
    return {
        "mint": mint,
        "trader_count": len(profiles),
        "smart_money_wallets": smart,
        "sniper_wallets": snipers,
        "traders": profiles[:50],
    }


@router.get("/wallet/creators")
async def creator_wallets(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, object]]:
    graduated_count = func.count().filter(Token.migrated.is_(True))
    async with request.app.state.database.sessions() as session:
        result = await session.execute(
            select(
                Token.creator_wallet,
                func.count(Token.mint).label("launch_count"),
                graduated_count.label("graduated_count"),
                func.count().filter(Outcome.rugged.is_(True)).label("rugged_count"),
                func.avg(Token.initial_market_cap_sol).label("average_initial_market_cap_sol"),
                func.min(Token.first_seen_at).label("first_seen_at"),
                func.max(Token.first_seen_at).label("last_seen_at"),
            )
            .outerjoin(Outcome, Outcome.mint == Token.mint)
            .where(Token.creator_wallet.is_not(None))
            .group_by(Token.creator_wallet)
            .order_by(func.count(Token.mint).desc(), func.max(Token.first_seen_at).desc())
            .limit(limit)
        )
        rows = result.all()

    return [creator_summary(row) for row in rows]


async def _trader_profiles(
    session,
    *,
    wallets: Optional[list[str]] = None,
    min_tokens: int = 1,
    limit: int = 300,
    since: Optional[datetime] = None,
) -> list[dict[str, object]]:
    """Aggregate per-wallet trading stats and attach a smart-money score.

    When ``wallets`` is given, only those wallets are profiled (e.g. the traders
    of one token); otherwise all trading wallets are ranked. Activity is limited
    to a recent lookback so the aggregation stays bounded as the table grows.
    """
    if since is None:
        since = datetime.now(timezone.utc) - TRADER_LOOKBACK
    buy = TokenEvent.side == "buy"
    early = buy & (
        TokenEvent.event_timestamp
        <= Token.first_seen_at + timedelta(seconds=TRADER_EARLY_WINDOW_SECONDS)
    )
    tokens_traded = func.count(distinct(TokenEvent.mint))

    statement = (
        select(
            TokenEvent.wallet,
            tokens_traded.label("tokens_traded"),
            func.count(distinct(case((buy & Outcome.graduated.is_(True), TokenEvent.mint))))
            .label("winners_bought"),
            func.count(distinct(case((early, TokenEvent.mint)))).label("early_entries"),
            func.count(distinct(case((TokenEvent.side == "sell", TokenEvent.mint)))).label("dumps"),
        )
        .join(Token, Token.mint == TokenEvent.mint)
        .outerjoin(Outcome, Outcome.mint == TokenEvent.mint)
        .where(
            TokenEvent.event_type == "trade",
            TokenEvent.wallet.is_not(None),
            TokenEvent.event_timestamp >= since,
        )
        .group_by(TokenEvent.wallet)
        .having(tokens_traded >= min_tokens)
        .order_by(tokens_traded.desc())
        .limit(limit)
    )
    if wallets is not None:
        if not wallets:
            return []
        statement = statement.where(TokenEvent.wallet.in_(wallets))

    rows = (await session.execute(statement)).all()

    profiles = []
    for row in rows:
        reputation = score_trader_wallet(
            tokens_traded=int(row.tokens_traded),
            winners_bought=int(row.winners_bought),
            early_entries=int(row.early_entries),
            dumps=int(row.dumps),
        )
        profiles.append(
            {
                "wallet": row.wallet,
                "tokens_traded": int(row.tokens_traded),
                "winners_bought": int(row.winners_bought),
                "early_entries": int(row.early_entries),
                "dumps": int(row.dumps),
                "smart_money_score": reputation.smart_money_score,
                "rug_score": reputation.rug_score,
                "band": reputation.band,
                "reasons": reputation.reasons,
            }
        )
    profiles.sort(
        key=lambda item: (item["smart_money_score"], item["tokens_traded"]), reverse=True
    )
    return profiles


async def _sniper_wallets(state, session, ttl_seconds: int = 120) -> set:
    """Cached set of wallets that behave like snipers/dumpers (band 'dumper').

    Recomputed at most every ``ttl_seconds`` since the global aggregation is not
    free and the auto-refreshing dashboard polls frequently.
    """
    now = datetime.now(timezone.utc)
    cached = getattr(state, "sniper_cache", None)
    if cached and (now - cached["at"]).total_seconds() < ttl_seconds:
        return cached["wallets"]
    profiles = await _trader_profiles(session, min_tokens=5, limit=2000)
    wallets = {p["wallet"] for p in profiles if p["band"] == "dumper"}
    state.sniper_cache = {"at": now, "wallets": wallets}
    return wallets


@router.get("/wallet/traders")
async def trader_wallets(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    min_tokens: int = Query(default=3, ge=1, le=50),
) -> list[dict[str, object]]:
    """Smart-money ranking of trading wallets from their buy/sell history.

    Declared before /wallet/{address} so the static path is not shadowed.
    """
    async with request.app.state.database.sessions() as session:
        profiles = await _trader_profiles(session, min_tokens=min_tokens, limit=limit * 3)
    return profiles[:limit]


@router.get("/wallet/{address}")
async def creator_wallet_detail(request: Request, address: str) -> dict[str, object]:
    graduated_count = func.count().filter(Token.migrated.is_(True))
    async with request.app.state.database.sessions() as session:
        summary_result = await session.execute(
            select(
                Token.creator_wallet,
                func.count(Token.mint).label("launch_count"),
                graduated_count.label("graduated_count"),
                func.count().filter(Outcome.rugged.is_(True)).label("rugged_count"),
                func.avg(Token.initial_market_cap_sol).label("average_initial_market_cap_sol"),
                func.min(Token.first_seen_at).label("first_seen_at"),
                func.max(Token.first_seen_at).label("last_seen_at"),
            )
            .outerjoin(Outcome, Outcome.mint == Token.mint)
            .where(Token.creator_wallet == address)
            .group_by(Token.creator_wallet)
        )
        row = summary_result.one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="wallet not found")

        token_result = await session.execute(
            select(Token)
            .where(Token.creator_wallet == address)
            .order_by(Token.first_seen_at.desc())
        )
        tokens = token_result.scalars().all()

    return {
        **creator_summary(row),
        "tokens": [
            {
                "mint": token.mint,
                "name": token.name,
                "symbol": token.symbol,
                "first_seen_at": token.first_seen_at,
                "initial_market_cap_sol": token.initial_market_cap_sol,
                "status": token.current_status,
                "migrated": token.migrated,
            }
            for token in tokens
        ],
    }


def creator_summary(row: object) -> dict[str, object]:
    launches = int(row.launch_count)
    graduates = int(row.graduated_count)
    rugged = int(getattr(row, "rugged_count", 0) or 0)
    graduation_rate = graduates / launches if launches else 0
    span = (row.last_seen_at - row.first_seen_at).total_seconds() if launches else 0.0
    reputation = score_creator_wallet(
        launch_count=launches,
        graduated_count=graduates,
        rugged_count=rugged,
        activity_span_seconds=span,
    )
    return {
        "wallet": row.creator_wallet,
        "launch_count": launches,
        "graduated_count": graduates,
        "rugged_count": rugged,
        "observed_graduation_rate": graduation_rate,
        "average_initial_market_cap_sol": row.average_initial_market_cap_sol,
        "first_seen_at": row.first_seen_at,
        "last_seen_at": row.last_seen_at,
        "data_maturity": "observed" if launches >= 3 else "insufficient_sample",
        "reputation_score": reputation.score,
        "reputation_band": reputation.band,
        "reputation_reasons": reputation.reasons,
    }


@router.get("/opportunities")
async def research_queue(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, object]]:
    async with request.app.state.database.sessions() as session:
        token_result = await session.execute(
            select(Token).order_by(Token.first_seen_at.desc()).limit(limit)
        )
        tokens = token_result.scalars().all()

        creator_result = await session.execute(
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
        creators = {row.creator_wallet: row for row in creator_result.all()}

        duplicate_result = await session.execute(
            select(
                Token.creator_wallet,
                Token.name,
                Token.symbol,
                func.count(Token.mint).label("identical_launch_count"),
            )
            .where(Token.creator_wallet.is_not(None))
            .group_by(Token.creator_wallet, Token.name, Token.symbol)
        )
        duplicates = {
            (row.creator_wallet, row.name, row.symbol): int(row.identical_launch_count)
            for row in duplicate_result.all()
        }

        mints = [token.mint for token in tokens]
        trades_by_mint: dict[str, list[TokenEvent]] = {}
        if mints:
            trade_result = await session.execute(
                select(TokenEvent)
                .where(
                    TokenEvent.mint.in_(mints),
                    TokenEvent.event_type == EventType.TRADE.value,
                )
                .order_by(TokenEvent.event_timestamp.asc())
            )
            for trade in trade_result.scalars().all():
                if trade.mint:
                    trades_by_mint.setdefault(trade.mint, []).append(trade)

        sniper_wallets = await _sniper_wallets(request.app.state, session)

    queue = []
    for token in tokens:
        creator = creators.get(token.creator_wallet)
        if creator is None:
            continue
        span = (creator.last_seen_at - creator.first_seen_at).total_seconds()
        token_trades = trades_by_mint.get(token.mint, [])
        trade_state = aggregate_trades(
            token_trades,
            creator_wallet=token.creator_wallet,
            initial_market_cap_sol=token.initial_market_cap_sol,
        )
        sniper_buyers = len(
            {t.wallet for t in token_trades if t.side == "buy" and t.wallet in sniper_wallets}
        )
        assessment = assess_structural_risk(
            creator_launch_count=int(creator.launch_count),
            creator_graduated_count=int(creator.graduated_count),
            identical_launch_count=duplicates.get(
                (token.creator_wallet, token.name, token.symbol), 1
            ),
            creator_activity_span_seconds=span,
            trade_state=trade_state,
        )
        reputation = score_creator_wallet(
            launch_count=int(creator.launch_count),
            graduated_count=int(creator.graduated_count),
            activity_span_seconds=span,
        )
        market_cap = trade_state.latest_market_cap_sol or token.initial_market_cap_sol
        alpha = compute_alpha_score(
            creator=reputation,
            trade_state=trade_state,
            structural_risk_score=assessment.score,
            sniper_buyers=sniper_buyers,
            market_cap_sol=float(market_cap) if market_cap is not None else None,
            feed_healthy=request.app.state.feed_health.connected,
            alert_min_score=request.app.state.settings.alpha_alert_min_score,
        )
        queue.append(
            {
                "mint": token.mint,
                "name": token.name,
                "symbol": token.symbol,
                "creator_wallet": token.creator_wallet,
                "first_seen_at": token.first_seen_at,
                "initial_market_cap_sol": token.initial_market_cap_sol,
                "creator_launch_count": int(creator.launch_count),
                "creator_graduated_count": int(creator.graduated_count),
                "identical_launch_count": duplicates.get(
                    (token.creator_wallet, token.name, token.symbol), 1
                ),
                "structural_risk_score": assessment.score,
                "risk_band": assessment.band,
                "reasons": assessment.reasons,
                "missing_signals": assessment.missing_signals,
                "data_completeness": assessment.data_completeness,
                "trade_eligible": assessment.trade_eligible,
                "trade_count": trade_state.trade_count,
                "estimated_holders": trade_state.estimated_holders,
                "top_holder_share": trade_state.top_holder_share,
                "net_sol_flow": float(trade_state.net_sol_flow),
                "creator_sold": trade_state.creator_sold,
                "sniper_buyers": sniper_buyers,
                "sniper_dominated": sniper_buyers >= 3,
                "alpha_score": alpha.score,
                "alpha_rug_risk": alpha.rug_risk,
                "alpha_alert_eligible": alpha.alert_eligible,
                "alpha_reasons": alpha.reasons,
                "alpha_warnings": alpha.warnings,
            }
        )

    # Headline ranking: alert-eligible first, then by alpha score (best first).
    return sorted(
        queue,
        key=lambda item: (not item["alpha_alert_eligible"], -item["alpha_score"]),
    )


@router.get("/model/readiness")
async def model_readiness(request: Request) -> dict[str, object]:
    async with request.app.state.database.sessions() as session:
        total_tokens = await session.scalar(select(func.count()).select_from(Token)) or 0
        positive_labels = (
            await session.scalar(
                select(func.count()).select_from(Outcome).where(Outcome.graduated.is_(True))
            )
            or 0
        )
        negative_labels = (
            await session.scalar(
                select(func.count()).select_from(Outcome).where(Outcome.graduated.is_(False))
            )
            or 0
        )
        feature_rows = await session.scalar(select(func.count()).select_from(TokenFeature)) or 0
        window_result = await session.execute(
            select(TokenFeature.feature_window_seconds, func.count(TokenFeature.id))
            .group_by(TokenFeature.feature_window_seconds)
            .order_by(TokenFeature.feature_window_seconds)
        )
        feature_windows = {str(row[0]): int(row[1]) for row in window_result.all()}

    readiness = dataset_readiness(
        total_tokens=total_tokens,
        positive_labels=positive_labels,
        negative_labels=negative_labels,
        feature_rows=feature_rows,
        feature_schema_complete=False,
    )
    readiness["feature_windows"] = feature_windows
    return readiness


@router.get("/model/evaluation")
async def model_evaluation(request: Request) -> dict[str, object]:
    state = request.app.state
    now = datetime.now(timezone.utc)
    cached = getattr(state, "model_evaluation_cache", None)
    if cached and (now - cached["computed_at"]).total_seconds() < _MODEL_EVAL_TTL_SECONDS:
        return cached["report"]

    async with state.database.sessions() as session:
        rows = await build_training_rows(session)
    # Training is CPU-bound; run off the event loop so the dashboard stays responsive.
    report = await asyncio.to_thread(train_and_evaluate_graduation_model, rows)
    report["computed_at"] = now.isoformat()
    state.model_evaluation_cache = {"computed_at": now, "report": report}
    return report


@router.get("/model/history")
async def model_history(
    request: Request,
    limit: int = Query(default=300, ge=1, le=2000),
) -> list[dict[str, object]]:
    """Chronological snapshots of the graduation model's measured edge over time."""
    async with request.app.state.database.sessions() as session:
        result = await session.execute(
            select(ModelEvaluation).order_by(ModelEvaluation.computed_at.desc()).limit(limit)
        )
        snapshots = list(result.scalars().all())

    snapshots.reverse()
    return [
        {
            "computed_at": snapshot.computed_at,
            "status": snapshot.status,
            "samples": snapshot.samples,
            "positive_labels": snapshot.positive_labels,
            "test_size": snapshot.test_size,
            "test_base_rate": float(snapshot.test_base_rate)
            if snapshot.test_base_rate is not None
            else None,
            "test_auc": float(snapshot.test_auc) if snapshot.test_auc is not None else None,
            "top_bucket_lift": float(snapshot.top_bucket_lift)
            if snapshot.top_bucket_lift is not None
            else None,
        }
        for snapshot in snapshots
    ]


@router.get("/paper/strategy")
async def paper_strategy() -> dict[str, object]:
    config = DEFAULT_CONFIG
    return {
        "mode": "paper",
        "strategy_name": config.strategy_name,
        "max_position_sol": config.max_position_sol,
        "slippage_bps": config.slippage_bps,
        "priority_fee_sol": config.priority_fee_sol,
        "stop_loss_drawdown": config.stop_loss_drawdown,
        "trailing_stop_drawdown": config.trailing_stop_drawdown,
        "min_alpha_score": config.min_alpha_score,
        "min_net_sol_flow": config.min_net_sol_flow,
        "min_bonding_curve_progress": config.min_bonding_curve_progress,
        "min_model_score": config.min_model_score,
        "require_model_score": config.require_model_score,
        "min_expected_return_score": config.min_expected_return_score,
        "require_expected_return_score": config.require_expected_return_score,
        "max_top_holder_share": config.max_top_holder_share,
        "take_profit_ladder": [
            {"multiple": multiple, "fraction": fraction}
            for multiple, fraction in config.take_profit_ladder
        ],
        "entry_filters": [
            "token trade-eligible from screening",
            "alpha score at or above strategy floor",
            "net SOL inflow at or above strategy floor",
            "bonding curve progress at or above strategy floor",
            "creator did not sell early",
            "top holder concentration below cap",
            "model graduation score at or above threshold",
            "expected-return score at or above threshold",
        ],
        "status": "live/backtest simulation activates once trade ingestion supplies a price series",
    }


@router.get("/paper/trades")
async def paper_trades(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, object]:
    """Paper-trade track record: open + closed simulated positions and a summary."""
    async with request.app.state.database.sessions() as session:
        # Summary aggregates over ALL trades; only the returned list is limited.
        rows = list(
            (
                await session.execute(
                    select(PaperTrade).order_by(PaperTrade.opened_at.desc())
                )
            ).scalars().all()
        )

    def pnl(trade: PaperTrade) -> float:
        return float(trade.realized_pnl_sol) if trade.realized_pnl_sol is not None else 0.0

    closed = [t for t in rows if t.status != "open"]
    wins = [t for t in closed if pnl(t) > 0]
    total_pnl = round(sum(pnl(t) for t in rows), 6)
    sol_usd = await _sol_usd_price(request.app.state)
    summary = {
        "open": sum(1 for t in rows if t.status == "open"),
        "closed": len(closed),
        "wins": len(wins),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "total_pnl_sol": total_pnl,
        "sol_usd_price": round(sol_usd, 2) if sol_usd else None,
        "total_pnl_usd": round(total_pnl * sol_usd, 2) if sol_usd else None,
        "best_multiple": round(
            max((float(t.max_unrealized_multiple or 0) for t in rows), default=0), 4
        ),
    }
    trades = [
        {
            "mint": t.mint,
            "opened_at": t.opened_at,
            "status": t.status,
            "entry_alpha_score": t.entry_alpha_score,
            "entry_market_cap_sol": float(t.entry_market_cap_sol)
            if t.entry_market_cap_sol is not None
            else None,
            "fraction_sold": float(t.fraction_sold),
            "realized_pnl_sol": pnl(t),
            "realized_multiple": float(t.realized_multiple)
            if t.realized_multiple is not None
            else None,
            "max_unrealized_multiple": float(t.max_unrealized_multiple)
            if t.max_unrealized_multiple is not None
            else None,
            "reasons": t.reasons,
        }
        for t in rows[:limit]
    ]
    return {"summary": summary, "trades": trades}


@router.get("/paper/expectancy")
async def paper_expectancy(
    request: Request, since: Optional[datetime] = None
) -> dict[str, object]:
    """Realized expectancy bucketed by entry alpha — does higher alpha actually pay?

    ``since`` restricts to trades opened at/after that time, so a strategy
    cutover (e.g. tight_scalp_v3 @ 2026-07-01T23:42Z) can be judged on
    forward data only.
    """
    async with request.app.state.database.sessions() as session:
        query = select(PaperTrade)
        if since is not None:
            query = query.where(PaperTrade.opened_at >= since)
        rows = (await session.execute(query)).scalars().all()
    records = [
        {
            "status": t.status,
            "entry_alpha_score": t.entry_alpha_score,
            "realized_pnl_sol": float(t.realized_pnl_sol)
            if t.realized_pnl_sol is not None
            else 0.0,
            "realized_multiple": float(t.realized_multiple)
            if t.realized_multiple is not None
            else None,
            "max_unrealized_multiple": float(t.max_unrealized_multiple)
            if t.max_unrealized_multiple is not None
            else None,
        }
        for t in rows
    ]
    buckets = expectancy_by_alpha_bucket(records)
    return {
        "buckets": buckets,
        "note": (
            "Edge exists only if a higher alpha bucket is net-positive. All-negative "
            "or flat means the entry signal has no tradeable edge."
        ),
    }
