"""Authenticated read API for shared launch and provider evidence."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, select

from pumpfun_intelligence.api.market_schemas import (
    MarketSummaryResponse,
    MarketTokenListResponse,
    ProviderHealthResponse,
    TokenDetailResponse,
    TokenEventResponse,
    TokenSummaryResponse,
)
from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.db.models import ServiceHeartbeat, Token, TokenEvent

router = APIRouter(prefix="/api/v1/market", tags=["market"])


async def _latest_ingestion_heartbeat(request: Request) -> ServiceHeartbeat | None:
    async with request.app.state.database.sessions() as session:
        return await session.scalar(
            select(ServiceHeartbeat)
            .where(ServiceHeartbeat.role == "ingestion")
            .order_by(ServiceHeartbeat.last_seen_at.desc())
            .limit(1)
        )


def _provider(details: dict[str, object], key: str) -> ProviderHealthResponse | None:
    value = details.get(key)
    return ProviderHealthResponse.model_validate(value) if isinstance(value, dict) else None


def _token_summary(token: Token) -> TokenSummaryResponse:
    return TokenSummaryResponse(
        mint=token.mint,
        name=token.name,
        symbol=token.symbol,
        creator_wallet=token.creator_wallet,
        first_seen_at=token.first_seen_at,
        initial_market_cap_sol=token.initial_market_cap_sol,
        status=token.current_status,
        migrated=token.migrated,
        migrated_at=token.migrated_at,
        amm_pool=token.amm_pool,
    )


@router.get("/summary", response_model=MarketSummaryResponse)
async def market_summary(
    request: Request,
    _principal: PrincipalDependency,
) -> MarketSummaryResponse:
    """Summarize durable market evidence and the latest ingestion heartbeat."""

    one_minute_ago = datetime.now(timezone.utc) - timedelta(minutes=1)
    async with request.app.state.database.sessions() as session:
        token_count = await session.scalar(select(func.count()).select_from(Token))
        event_count = await session.scalar(select(func.count()).select_from(TokenEvent))
        migrated_count = await session.scalar(
            select(func.count()).select_from(Token).where(Token.migrated.is_(True))
        )
        recent_count = await session.scalar(
            select(func.count())
            .select_from(TokenEvent)
            .where(TokenEvent.received_at >= one_minute_ago)
        )
    heartbeat = await _latest_ingestion_heartbeat(request)
    stale_after = timedelta(
        seconds=max(60, request.app.state.settings.heartbeat_interval_seconds * 3)
    )
    details = heartbeat.details if heartbeat else {}
    return MarketSummaryResponse(
        tokens=token_count or 0,
        events=event_count or 0,
        migrated_tokens=migrated_count or 0,
        events_per_minute=recent_count or 0,
        ingestion_enabled=request.app.state.settings.ingestion_enabled,
        trading_mode=request.app.state.settings.trading_mode,
        ingestion_last_seen_at=heartbeat.last_seen_at if heartbeat else None,
        ingestion_stale=(
            heartbeat.last_seen_at < datetime.now(timezone.utc) - stale_after if heartbeat else None
        ),
        pumpportal=_provider(details, "pumpportal"),
        solana_rpc=_provider(details, "solana_rpc"),
    )


@router.get("/tokens", response_model=MarketTokenListResponse)
async def list_tokens(
    request: Request,
    _principal: PrincipalDependency,
    limit: int = Query(default=100, ge=1, le=500),
) -> MarketTokenListResponse:
    """Return the newest launches without applying an autonomous ranking."""

    async with request.app.state.database.sessions() as session:
        tokens = list(
            (
                await session.scalars(
                    select(Token).order_by(Token.first_seen_at.desc()).limit(limit)
                )
            ).all()
        )
    return MarketTokenListResponse(items=[_token_summary(token) for token in tokens])


@router.get("/tokens/{mint}", response_model=TokenDetailResponse)
async def token_detail(
    request: Request,
    mint: str,
    _principal: PrincipalDependency,
) -> TokenDetailResponse:
    """Return launch metadata and the newest normalized events for one mint."""

    async with request.app.state.database.sessions() as session:
        token = await session.get(Token, mint)
        if token is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
        events = list(
            (
                await session.scalars(
                    select(TokenEvent)
                    .where(TokenEvent.mint == mint)
                    .order_by(TokenEvent.received_at.desc())
                    .limit(50)
                )
            ).all()
        )
    summary = _token_summary(token)
    return TokenDetailResponse(
        **summary.model_dump(),
        metadata_uri=token.metadata_uri,
        bonding_curve_address=token.bonding_curve_address,
        events=[
            TokenEventResponse(
                event_type=event.event_type,
                side=event.side,
                wallet=event.wallet,
                sol_amount=event.sol_amount,
                market_cap_sol=event.market_cap_sol,
                tx_signature=event.tx_signature,
                event_timestamp=event.event_timestamp,
                received_at=event.received_at,
                source=event.source,
            )
            for event in events
        ],
    )
