"""Validated environment settings shared by every backend process role."""

from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    # Development may use the seeded local principal; production must authenticate.
    auth_required: bool = False
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    database_url: str = "postgresql+asyncpg://pumpfun:pumpfun@localhost:5432/pumpfun"
    # Optional ephemeral fan-out for the live WebSocket stream. PostgreSQL stays the
    # only durable store; without a URL the stream is disabled and nothing else changes.
    redis_url: Optional[str] = None
    live_stream_publish_buffer: int = Field(default=5000, ge=100, le=100_000)
    live_stream_client_queue_size: int = Field(default=500, ge=10, le=10_000)
    pumpportal_ws_url: str = "wss://pumpportal.fun/api/data"
    pumpportal_api_key: Optional[str] = None
    ingestion_enabled: bool = False
    trade_ingestion_enabled: bool = False
    # Free on-chain trade ingestion via a Solana RPC websocket (no key/fees).
    solana_rpc_ws_url: str = "wss://api.mainnet-beta.solana.com"
    rpc_trade_ingestion_enabled: bool = False
    # Optional: a free Helius key yields a far more reliable RPC than the public
    # endpoint. When set, it takes precedence over solana_rpc_ws_url.
    helius_api_key: Optional[str] = None
    # Selective trade streaming: only watch a token's trades for this window after
    # launch, capped at this many concurrent tokens. Keeps credit/data use bounded
    # (vs subscribing to the whole program firehose).
    trade_watch_window_seconds: float = Field(default=480, gt=0)  # 8 minutes
    max_watched_tokens: int = Field(default=150, gt=0)
    # Invariant: raw events remain immutable until archive and restore exist.
    trade_event_retention_days: Literal[0] = 0
    # Poll Jupiter's free price API for open paper positions on migrated
    # tokens, so graduated winners keep an observable price series instead of
    # being censored the moment they leave the bonding curve.
    graduated_price_poll_enabled: bool = True
    graduated_price_poll_seconds: float = Field(default=30, gt=0)
    jupiter_api_key: Optional[str] = None
    # A non-migrated token observed for at least this long is labeled as not
    # graduating. Pump.fun tokens that graduate almost always do so well within
    # this window; tune as more outcome data accumulates.
    graduation_label_horizon_seconds: float = Field(default=21600, gt=0)  # 6 hours
    heartbeat_interval_seconds: float = Field(default=20, gt=0)
    reconnect_min_seconds: float = Field(default=1, gt=0)
    reconnect_max_seconds: float = Field(default=30, gt=0)
    # Training runs execute only in the separately deployed worker process.
    training_worker_poll_seconds: float = Field(default=2, gt=0)
    training_worker_lease_seconds: float = Field(default=60, gt=5)
    training_worker_heartbeat_seconds: float = Field(default=15, gt=0)
    training_worker_max_attempts: int = Field(default=3, ge=1, le=20)
    training_worker_retry_seconds: float = Field(default=30, gt=0)
    # Paper decisions run only in the standalone worker and fail closed on stale feeds.
    paper_worker_poll_seconds: float = Field(default=2, gt=0)
    paper_worker_batch_size: int = Field(default=100, ge=1, le=5000)
    paper_worker_lease_seconds: float = Field(default=120, gt=5)
    paper_data_health_max_staleness_seconds: float = Field(default=60, gt=0)
    paper_quote_wait_seconds: float = Field(default=30, ge=0)
    model_code_version: str = Field(default="development", min_length=1, max_length=64)
    trading_mode: Literal["paper"] = "paper"

    @model_validator(mode="after")
    def validate_backoff(self) -> "Settings":
        if self.reconnect_max_seconds < self.reconnect_min_seconds:
            raise ValueError("reconnect_max_seconds must be >= reconnect_min_seconds")
        if self.trade_ingestion_enabled and not self.pumpportal_api_key:
            raise ValueError("pumpportal_api_key is required when trade ingestion is enabled")
        if self.training_worker_heartbeat_seconds >= self.training_worker_lease_seconds:
            raise ValueError("training worker heartbeat must be shorter than its lease")
        if self.app_env == "production" and not self.auth_required:
            raise ValueError("authentication must be enabled in production")
        return self

    def solana_rpc_url(self) -> str:
        if self.helius_api_key:
            return f"wss://mainnet.helius-rpc.com/?api-key={self.helius_api_key}"
        return self.solana_rpc_ws_url

    def pumpportal_feed_url(self) -> str:
        if not self.pumpportal_api_key:
            return self.pumpportal_ws_url
        separator = "&" if "?" in self.pumpportal_ws_url else "?"
        return f"{self.pumpportal_ws_url}{separator}api-key={self.pumpportal_api_key}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
