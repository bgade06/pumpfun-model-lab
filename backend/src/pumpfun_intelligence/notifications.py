"""Telegram alerts — the supervised "ping me" layer.

Alerts fire on paper-trade events (an entry = a token cleared the alpha bar; a
close = the exit logic finished), so dedup is automatic (one paper position per
mint). Gated on config: with no token set, every send is a safe no-op, so this
ships dark and activates the moment a BotFather token + chat id are configured.
No new dependency — uses stdlib urllib off the event loop.
"""

import asyncio
import logging
import urllib.parse
import urllib.request
from typing import Optional

from pumpfun_intelligence.config import Settings

logger = logging.getLogger(__name__)


def telegram_configured(settings: Settings) -> bool:
    return bool(settings.telegram_bot_token and settings.telegram_chat_id)


def format_entry_alert(
    *,
    name: Optional[str],
    symbol: Optional[str],
    mint: str,
    market_cap_sol: Optional[float],
    alpha_score: int,
    reasons: list[str],
    warnings: list[str],
) -> str:
    mc = f"{market_cap_sol:.1f}" if market_cap_sol is not None else "?"
    lines = [
        "🚨 Pump.fun Candidate",
        f"Name: {name or 'Unknown'} ({symbol or '—'})",
        f"Mint: {mint}",
        f"Market Cap: {mc} SOL",
        f"Alpha Score: {alpha_score}",
        "",
        "Why:",
        *[f"- {r}" for r in reasons[:4]],
    ]
    if warnings:
        lines += ["", "Warnings:", *[f"- {w}" for w in warnings[:3]]]
    lines += ["", "Paper entry recorded (no real order). Your call to act."]
    return "\n".join(lines)


def format_exit_alert(
    *,
    name: Optional[str],
    symbol: Optional[str],
    mint: str,
    status: str,
    realized_multiple: Optional[float],
    realized_pnl_sol: float,
) -> str:
    mult = f"{realized_multiple:.2f}x" if realized_multiple is not None else "—"
    emoji = "✅" if realized_pnl_sol > 0 else "🔻"
    return "\n".join(
        [
            f"{emoji} Paper position closed ({status})",
            f"{name or 'Unknown'} ({symbol or '—'})",
            f"Mint: {mint}",
            f"Realized: {mult}  |  PnL: {realized_pnl_sol:+.4f} SOL",
            "Exit signal fired — consider closing your position.",
        ]
    )


def _post(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    request = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read()


async def send_telegram(settings: Settings, text: str) -> bool:
    """Send a Telegram message. No-op (returns False) if not configured.

    Never raises into the caller — a failed alert must not break the scheduler.
    """
    if not telegram_configured(settings):
        return False
    try:
        await asyncio.to_thread(
            _post, settings.telegram_bot_token, settings.telegram_chat_id, text
        )
        return True
    except Exception as exc:  # noqa: BLE001 - alerts are best-effort
        logger.warning("telegram alert failed: %s", exc)
        return False
