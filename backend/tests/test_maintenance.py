from datetime import datetime, timezone

import pytest

from pumpfun_intelligence.ingestion.solana_rpc import trade_event_to_normalized
from pumpfun_intelligence.maintenance import (
    RawEventArchiveRequiredError,
    prune_old_trade_events,
)


class _FakeResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _FakeSession:
    def __init__(self, rowcount: int) -> None:
        self._rowcount = rowcount
        self.executed = False
        self.committed = False

    async def execute(self, _statement) -> _FakeResult:
        self.executed = True
        return _FakeResult(self._rowcount)

    async def commit(self) -> None:
        self.committed = True


async def test_prune_disabled_when_retention_zero() -> None:
    session = _FakeSession(rowcount=5)
    deleted = await prune_old_trade_events(session, retention_days=0)
    assert deleted == 0
    assert session.executed is False


async def test_prune_rejects_destructive_retention_without_archive() -> None:
    session = _FakeSession(rowcount=42)
    with pytest.raises(RawEventArchiveRequiredError, match="archive/restore"):
        await prune_old_trade_events(session, retention_days=30)
    assert session.executed is False
    assert session.committed is False


def test_rpc_trade_event_drops_raw_payload() -> None:
    # Disk-growth control: trade events store no redundant raw payload.
    decoded = {
        "mint": "m",
        "user": "u",
        "is_buy": True,
        "sol_amount": 1,
        "token_amount": 2,
        "market_cap_sol": 30,
        "bonding_curve_progress": 0,
        "timestamp": 1_781_000_000,
    }
    event = trade_event_to_normalized(decoded, "sig", datetime.now(timezone.utc))
    assert event.raw_payload == {}
    # The signal is preserved in typed fields, not the blob.
    assert event.tx_signature == "sig"
    assert event.market_cap_sol == 30
