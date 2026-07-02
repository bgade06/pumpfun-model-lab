"""Post-graduation price snapshots via Jupiter's free price API.

Once a token migrates off the bonding curve, the pump.fun program emits no
further trades for it and our feed goes blind — exactly when the payoff we
predict (graduation) happens. Open paper positions on migrated tokens were
therefore unobservable: winners got censored instead of measured.

This module polls Jupiter's lite price endpoint (free, no key, one batched
GET per cycle) for every open paper position on a migrated token and stores
the SOL-denominated market cap as a ``price_snapshot`` TokenEvent. The paper
monitor includes snapshots in its price series, so graduated positions ride
the same staged-exit logic as on-curve ones. Feature engineering and wallet
scoring filter on event_type == "trade" and are unaffected.
"""

import asyncio
import json
import logging
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperTrade, Token, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType

logger = logging.getLogger(__name__)

JUPITER_PRICE_URL = "https://lite-api.jup.ag/price/v3"
SOL_MINT = "So11111111111111111111111111111111111111112"
TOTAL_SUPPLY = 1_000_000_000  # pump.fun tokens have a fixed 1B supply
MAX_IDS_PER_REQUEST = 99  # one slot reserved for the SOL mint


def parse_market_caps(
    payload: dict[str, Any], mints: list[str]
) -> dict[str, Decimal]:
    """Pure: Jupiter v3 payload -> {mint: market_cap_sol}.

    Market cap = (token USD price / SOL USD price) * 1B supply. Mints missing
    from the payload (not yet indexed) or with zero prices are skipped.
    """
    sol_usd = (payload.get(SOL_MINT) or {}).get("usdPrice")
    if not sol_usd or sol_usd <= 0:
        return {}
    out: dict[str, Decimal] = {}
    for mint in mints:
        usd = (payload.get(mint) or {}).get("usdPrice")
        if usd and usd > 0:
            out[mint] = (
                Decimal(str(usd)) / Decimal(str(sol_usd)) * TOTAL_SUPPLY
            )
    return out


def _fetch_json(url: str) -> dict[str, Any]:
    # lite-api.jup.ag sits behind Cloudflare, which 403s the default
    # Python-urllib user agent; a curl UA passes.
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "curl/8.5.0"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


async def fetch_market_caps(mints: list[str]) -> dict[str, Decimal]:
    """Fetch SOL-denominated market caps for mints (batched, off the loop)."""
    caps: dict[str, Decimal] = {}
    for start in range(0, len(mints), MAX_IDS_PER_REQUEST):
        chunk = mints[start : start + MAX_IDS_PER_REQUEST]
        url = f"{JUPITER_PRICE_URL}?ids={','.join([SOL_MINT, *chunk])}"
        payload = await asyncio.to_thread(_fetch_json, url)
        caps.update(parse_market_caps(payload, chunk))
    return caps


async def snapshot_open_graduated_positions(
    session: AsyncSession, now: Optional[datetime] = None
) -> int:
    """Store one price_snapshot per open paper position on a migrated token."""
    now = now or datetime.now(timezone.utc)
    mints = [
        row[0]
        for row in (
            await session.execute(
                select(PaperTrade.mint)
                .join(Token, Token.mint == PaperTrade.mint)
                .where(PaperTrade.status == "open", Token.migrated.is_(True))
            )
        ).all()
    ]
    if not mints:
        return 0
    caps = await fetch_market_caps(mints)
    for mint, market_cap_sol in caps.items():
        session.add(
            TokenEvent(
                mint=mint,
                event_type=EventType.PRICE_SNAPSHOT.value,
                market_cap_sol=market_cap_sol,
                source="jupiter_price",
                event_timestamp=now,
                received_at=now,
                raw_payload={},
            )
        )
    if caps:
        await session.commit()
    return len(caps)


async def run_graduated_price_scheduler(
    database: Database,
    settings: Settings,
    interval_seconds: Optional[float] = None,
) -> None:
    interval = interval_seconds or settings.graduated_price_poll_seconds
    while True:
        try:
            async with database.sessions() as session:
                stored = await snapshot_open_graduated_positions(session)
            if stored:
                logger.info("stored %d graduated price snapshot(s)", stored)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("graduated price poll failed")
        await asyncio.sleep(interval)
