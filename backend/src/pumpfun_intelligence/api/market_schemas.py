"""Versioned contracts for shared live-market evidence."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class MarketContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ProviderHealthResponse(MarketContract):
    connected: bool = False
    started_at: datetime | None = None
    connected_at: datetime | None = None
    last_event_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    events_received: int = 0
    events_stored: int = 0
    events_rejected: int = 0
    reconnects: int = 0
    bytes_received: int = 0
    watched_tokens: int = 0


class MarketSummaryResponse(MarketContract):
    schema_version: str = "market_summary_v1"
    tokens: int
    events: int
    migrated_tokens: int
    events_per_minute: int
    ingestion_enabled: bool
    trading_mode: str
    ingestion_last_seen_at: datetime | None
    ingestion_stale: bool | None
    pumpportal: ProviderHealthResponse | None
    solana_rpc: ProviderHealthResponse | None


class TokenSummaryResponse(MarketContract):
    mint: str
    name: str | None
    symbol: str | None
    creator_wallet: str | None
    first_seen_at: datetime
    initial_market_cap_sol: Decimal | None
    status: str
    migrated: bool
    migrated_at: datetime | None
    amm_pool: str | None


class MarketTokenListResponse(MarketContract):
    schema_version: str = "market_token_list_v1"
    items: list[TokenSummaryResponse]


class TokenEventResponse(MarketContract):
    event_type: str
    side: str | None
    wallet: str | None
    sol_amount: Decimal | None
    market_cap_sol: Decimal | None
    tx_signature: str | None
    event_timestamp: datetime | None
    received_at: datetime
    source: str


class TokenDetailResponse(TokenSummaryResponse):
    schema_version: str = "market_token_detail_v1"
    metadata_uri: str | None
    bonding_curve_address: str | None
    events: list[TokenEventResponse] = Field(default_factory=list)
