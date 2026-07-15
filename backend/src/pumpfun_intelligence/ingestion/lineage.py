"""Funding-lineage capture (Wallet_Graph_Plan Phase B).

Wallet rotation defeats per-wallet reputation, but every fresh wallet must
be FUNDED and the funding transfer is public. This service resolves "who
funded this wallet" for the wallets that matter — creators of tokens that
gain traction and the first buyers of near-candidates — building the edge
set from which operator clusters are derived (Phase C).

Cost discipline: strict daily RPC budget (Helius free tier ≈ 1M credits/mo,
or the public endpoint), aggressive terminal caching (a wallet is fetched
once, ever), and fresh-wallet bias (one signature page resolves a new
wallet; long-history wallets are marked 'deep' and skipped — they are
infra/CEX-like, which is itself information).
"""

import asyncio
import json
import logging
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import Token, TokenEvent, WalletLineage
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType

logger = logging.getLogger(__name__)

# Known exchange / infra hot wallets: lineage terminates here and the label
# itself is a feature ("CEX-funded fresh wallet"). Expand as identified.
KNOWN_CEX = {
    "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",  # Binance
    "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9",  # Binance 2
    "2AQdpHJ2JpcEgPiATUXjQxA8QmafFegfQwSLWSprPicm",  # Coinbase
    "H8sMJSCQxfKiFTCfDR3DUMLPwcRbM61LGFJ8N4dK3WjS",  # Coinbase 2
    "AC5RDfQFmDS1deWZos921JfqscXdByf8BKHs5ACWjtW2",  # Bybit
    "5VCwKtCXgCJ6kit5FybXjvriW3xELsFDhYrPSqtJNmcD",  # OKX
}
MAX_SIGNATURE_PAGE = 1000  # one page; more history = 'deep' terminal
CREATOR_BONDING_FLOOR = 0.10
BUYER_BONDING_FLOOR = 0.30
FIRST_BUYERS = 10
TARGET_LOOKBACK_MINUTES = 90
MAX_DEPTH = 2


def extract_funder(tx: dict[str, Any], wallet: str) -> Optional[str]:
    """Pure: first SOL transfer INTO wallet from a parsed transaction."""
    message = (tx.get("transaction") or {}).get("message") or {}
    instructions = list(message.get("instructions") or [])
    for inner in (tx.get("meta") or {}).get("innerInstructions") or []:
        instructions.extend(inner.get("instructions") or [])
    for ix in instructions:
        parsed = ix.get("parsed") if isinstance(ix, dict) else None
        if not isinstance(parsed, dict):
            continue
        info = parsed.get("info") or {}
        if (
            parsed.get("type") in ("transfer", "createAccount", "transferChecked")
            and info.get("destination", info.get("newAccount")) == wallet
            and info.get("source", info.get("fundingAccount"))
        ):
            return info.get("source") or info.get("fundingAccount")
    # Fallback: the fee payer of the wallet's oldest transaction.
    keys = message.get("accountKeys") or []
    if keys:
        first = keys[0]
        payer = first.get("pubkey") if isinstance(first, dict) else first
        if payer and payer != wallet:
            return payer
    return None


class LineageResolver:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.url = settings.solana_http_url()
        self.source = "helius" if settings.helius_api_key else "public"
        # Public endpoint needs gentler pacing than Helius.
        self.pace_seconds = 0.2 if settings.helius_api_key else 0.6
        self._budget_day: Optional[str] = None
        self._spent = 0

    def _budget_left(self) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        if today != self._budget_day:
            self._budget_day = today
            self._spent = 0
        return self.settings.lineage_daily_budget - self._spent

    def _rpc_blocking(self, method: str, params: list[Any]) -> Any:
        body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode()
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "curl/8.5.0"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read()).get("result")

    async def _rpc(self, method: str, params: list[Any]) -> Any:
        self._spent += 1
        result = await asyncio.to_thread(self._rpc_blocking, method, params)
        await asyncio.sleep(self.pace_seconds)
        return result

    async def resolve(self, wallet: str, depth: int) -> WalletLineage:
        """One funding edge for wallet. Never raises; errors become status rows."""
        now = datetime.now(timezone.utc)
        row = WalletLineage(
            wallet=wallet, depth=depth, status="error", source=self.source, fetched_at=now
        )
        try:
            sigs = await self._rpc(
                "getSignaturesForAddress", [wallet, {"limit": MAX_SIGNATURE_PAGE}]
            )
            if sigs is None:
                return row
            if len(sigs) >= MAX_SIGNATURE_PAGE:
                row.status = "deep"
                return row
            if not sigs:
                row.status = "unresolved"
                return row
            oldest = sigs[-1]
            tx = await self._rpc(
                "getTransaction",
                [
                    oldest["signature"],
                    {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
                ],
            )
            if tx is None:
                row.status = "unresolved"
                return row
            funder = extract_funder(tx, wallet)
            if funder is None:
                row.status = "unresolved"
                return row
            row.funded_by = funder
            row.tx_signature = oldest["signature"]
            block_time = oldest.get("blockTime") or tx.get("blockTime")
            if block_time:
                row.funded_at = datetime.fromtimestamp(block_time, tz=timezone.utc)
            row.status = "cex" if funder in KNOWN_CEX else "resolved"
            return row
        except Exception as exc:  # noqa: BLE001 - budget-capped best effort
            logger.warning("lineage resolve failed for %s: %s", wallet, exc)
            return row


async def select_targets(session: AsyncSession, limit: int) -> list[tuple[str, int]]:
    """(wallet, depth) list to resolve next, most-valuable first, uncached only."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=TARGET_LOOKBACK_MINUTES)
    targets: dict[str, int] = {}

    # 1) creators of tokens that gained traction recently
    creator_rows = (
        await session.execute(
            select(Token.creator_wallet)
            .join(TokenEvent, TokenEvent.mint == Token.mint)
            .where(
                Token.first_seen_at >= cutoff,
                Token.creator_wallet.is_not(None),
                TokenEvent.event_type == EventType.TRADE.value,
                TokenEvent.bonding_curve_progress >= CREATOR_BONDING_FLOOR,
            )
            .distinct()
            .limit(limit * 3)
        )
    ).all()
    for (wallet,) in creator_rows:
        targets.setdefault(wallet, 1)

    # 2) first buyers of near-candidate tokens
    candidate_mints = [
        r[0]
        for r in (
            await session.execute(
                select(TokenEvent.mint)
                .where(
                    TokenEvent.event_type == EventType.TRADE.value,
                    TokenEvent.received_at >= cutoff,
                    TokenEvent.bonding_curve_progress >= BUYER_BONDING_FLOOR,
                )
                .distinct()
                .limit(limit)
            )
        ).all()
        if r[0]
    ]
    for mint in candidate_mints[:50]:
        buyer_rows = (
            await session.execute(
                select(TokenEvent.wallet)
                .where(
                    TokenEvent.mint == mint,
                    TokenEvent.event_type == EventType.TRADE.value,
                    TokenEvent.side == "buy",
                    TokenEvent.wallet.is_not(None),
                )
                .order_by(TokenEvent.event_timestamp.asc())
                .limit(FIRST_BUYERS)
            )
        ).all()
        for (wallet,) in buyer_rows:
            targets.setdefault(wallet, 1)

    # 3) unresolved funding parents (walk the graph one hop up)
    parent_rows = (
        await session.execute(
            select(WalletLineage.funded_by, func.min(WalletLineage.depth))
            .where(
                WalletLineage.status == "resolved",
                WalletLineage.depth < MAX_DEPTH,
                WalletLineage.funded_by.is_not(None),
            )
            .group_by(WalletLineage.funded_by)
            .limit(limit)
        )
    ).all()
    for wallet, depth in parent_rows:
        targets.setdefault(wallet, int(depth) + 1)

    if not targets:
        return []
    wallets = list(targets)
    known: set[str] = set()
    for start in range(0, len(wallets), 5000):
        chunk = wallets[start : start + 5000]
        known.update(
            w
            for (w,) in (
                await session.execute(
                    select(WalletLineage.wallet).where(WalletLineage.wallet.in_(chunk))
                )
            ).all()
        )
    fresh = [(w, d) for w, d in targets.items() if w not in known]
    # Shallow (direct) wallets first — they are the operators' newest layer.
    fresh.sort(key=lambda pair: pair[1])
    return fresh[:limit]


async def run_lineage_scheduler(database: Database, settings: Settings) -> None:
    resolver = LineageResolver(settings)
    while True:
        try:
            budget = resolver._budget_left()
            if budget > 0:
                async with database.sessions() as session:
                    # Each resolve costs ~2 RPC calls; keep cycles small.
                    targets = await select_targets(session, min(60, budget // 2))
                    resolved = 0
                    for wallet, depth in targets:
                        if resolver._budget_left() <= 1:
                            break
                        session.add(await resolver.resolve(wallet, depth))
                        await session.commit()
                        resolved += 1
                    if resolved:
                        logger.info(
                            "lineage: resolved %d wallets (budget left %d)",
                            resolved,
                            resolver._budget_left(),
                        )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("lineage cycle failed")
        await asyncio.sleep(settings.lineage_interval_seconds)
