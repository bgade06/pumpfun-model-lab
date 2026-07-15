from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://pumpfun:pumpfun@localhost:5432/pumpfun"
    redis_url: str = "redis://localhost:6379/0"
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
    # Delete raw trade events older than this to bound disk growth (features and
    # labels are already derived by then). 0 disables pruning. Must exceed the
    # trader scoring lookback (7d) so recent behavior is preserved.
    trade_event_retention_days: int = Field(default=30, ge=0)
    # Minimum alpha score to fire an alert / open a paper position. Lower it to
    # exercise the loop on current data; raise it for production selectivity.
    alpha_alert_min_score: int = Field(default=80, ge=0, le=100)
    # Funding-lineage capture (Wallet_Graph_Plan Phase B): resolve who funded
    # creator/early-buyer wallets via targeted RPC lookups. Budget-capped so
    # the Helius free tier (or the public RPC) is never exhausted.
    lineage_enabled: bool = True
    lineage_daily_budget: int = Field(default=8000, ge=0)
    lineage_interval_seconds: float = Field(default=60, gt=0)
    solana_rpc_http_url: str = "https://api.mainnet-beta.solana.com"
    # Poll Jupiter's free price API for open paper positions on migrated
    # tokens, so graduated winners keep an observable price series instead of
    # being censored the moment they leave the bonding curve.
    graduated_price_poll_enabled: bool = True
    graduated_price_poll_seconds: float = Field(default=30, gt=0)
    # How long a paper position is held before force-closing at the last price.
    # pump.fun moves play out over hours; too short truncates winners mid-run.
    paper_max_hold_seconds: float = Field(default=21600, gt=0)  # 6 hours
    # A non-migrated token observed for at least this long is labeled as not
    # graduating. Pump.fun tokens that graduate almost always do so well within
    # this window; tune as more outcome data accumulates.
    graduation_label_horizon_seconds: float = Field(default=21600, gt=0)  # 6 hours
    heartbeat_interval_seconds: float = Field(default=20, gt=0)
    reconnect_min_seconds: float = Field(default=1, gt=0)
    reconnect_max_seconds: float = Field(default=30, gt=0)
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    trading_mode: Literal["paper"] = "paper"

    @model_validator(mode="after")
    def validate_backoff(self) -> "Settings":
        if self.reconnect_max_seconds < self.reconnect_min_seconds:
            raise ValueError("reconnect_max_seconds must be >= reconnect_min_seconds")
        if self.trade_ingestion_enabled and not self.pumpportal_api_key:
            raise ValueError("pumpportal_api_key is required when trade ingestion is enabled")
        return self

    def solana_rpc_url(self) -> str:
        if self.helius_api_key:
            return f"wss://mainnet.helius-rpc.com/?api-key={self.helius_api_key}"
        return self.solana_rpc_ws_url

    def solana_http_url(self) -> str:
        if self.helius_api_key:
            return f"https://mainnet.helius-rpc.com/?api-key={self.helius_api_key}"
        return self.solana_rpc_http_url

    def pumpportal_feed_url(self) -> str:
        if not self.pumpportal_api_key:
            return self.pumpportal_ws_url
        separator = "&" if "?" in self.pumpportal_ws_url else "?"
        return f"{self.pumpportal_ws_url}{separator}api-key={self.pumpportal_api_key}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
