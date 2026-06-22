from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.notifications import (
    format_entry_alert,
    format_exit_alert,
    send_telegram,
    telegram_configured,
)


def test_telegram_configured_requires_both() -> None:
    assert telegram_configured(Settings(_env_file=None)) is False
    assert telegram_configured(
        Settings(_env_file=None, telegram_bot_token="t")
    ) is False
    assert telegram_configured(
        Settings(_env_file=None, telegram_bot_token="t", telegram_chat_id="123")
    ) is True


def test_entry_alert_format() -> None:
    text = format_entry_alert(
        name="DogeKiller", symbol="DK", mint="abc123",
        market_cap_sol=45.0, alpha_score=84,
        reasons=["proven creator", "net SOL inflow"], warnings=["1 sniper buying"],
    )
    assert "🚨" in text
    assert "DogeKiller (DK)" in text
    assert "Alpha Score: 84" in text
    assert "proven creator" in text
    assert "Warnings:" in text


def test_exit_alert_format_win_and_loss() -> None:
    win = format_exit_alert(
        name="DK", symbol="DK", mint="abc", status="closed",
        realized_multiple=2.4, realized_pnl_sol=0.06,
    )
    assert "✅" in win and "2.40x" in win
    loss = format_exit_alert(
        name="DK", symbol="DK", mint="abc", status="stopped",
        realized_multiple=0.5, realized_pnl_sol=-0.02,
    )
    assert "🔻" in loss


async def test_send_telegram_noop_when_unconfigured() -> None:
    # No token configured -> safe no-op, no network call, returns False.
    sent = await send_telegram(Settings(_env_file=None), "hello")
    assert sent is False
