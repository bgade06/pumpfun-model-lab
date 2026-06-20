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
