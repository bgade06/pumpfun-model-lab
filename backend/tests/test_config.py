import pytest
from pydantic import ValidationError

from pumpfun_intelligence.config import Settings


def test_live_trading_cannot_be_enabled() -> None:
    with pytest.raises(ValidationError):
        Settings(trading_mode="live")


def test_reconnect_bounds_are_validated() -> None:
    with pytest.raises(ValidationError, match="reconnect_max_seconds"):
        Settings(reconnect_min_seconds=10, reconnect_max_seconds=1)


def test_trade_ingestion_requires_api_key() -> None:
    with pytest.raises(ValidationError, match="pumpportal_api_key"):
        Settings(trade_ingestion_enabled=True)


def test_api_key_is_added_to_feed_url() -> None:
    settings = Settings(pumpportal_api_key="secret")

    assert settings.pumpportal_feed_url().endswith("?api-key=secret")


def test_solana_rpc_url_defaults_to_public() -> None:
    # _env_file=None isolates the test from a developer's local .env.
    settings = Settings(_env_file=None)
    assert settings.helius_api_key is None
    assert settings.solana_rpc_url() == settings.solana_rpc_ws_url


def test_raw_event_pruning_is_disabled() -> None:
    settings = Settings(_env_file=None)
    assert settings.trade_event_retention_days == 0


def test_raw_event_pruning_cannot_be_enabled_before_archive_exists() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, trade_event_retention_days=30)


def test_helius_key_overrides_rpc_url() -> None:
    settings = Settings(helius_api_key="abc123", solana_rpc_ws_url="wss://example.com")
    url = settings.solana_rpc_url()
    assert url == "wss://mainnet.helius-rpc.com/?api-key=abc123"


def test_training_heartbeat_must_fit_inside_lease() -> None:
    with pytest.raises(ValidationError, match="heartbeat"):
        Settings(
            _env_file=None,
            training_worker_heartbeat_seconds=30,
            training_worker_lease_seconds=30,
        )
