from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.labeling import compute_outcome_labels, finalize_due_outcomes

BASE = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)


def token(
    *,
    initial: Optional[str] = "30",
    migrated: bool = False,
    migrated_at: Optional[datetime] = None,
    creator: str = "dev",
    first_seen: datetime = BASE,
) -> SimpleNamespace:
    return SimpleNamespace(
        mint="mint",
        initial_market_cap_sol=Decimal(initial) if initial is not None else None,
        migrated=migrated,
        migrated_at=migrated_at,
        creator_wallet=creator,
        first_seen_at=first_seen,
    )


def trade(side: str, wallet: str, market_cap: str, offset: int) -> SimpleNamespace:
    return SimpleNamespace(
        mint="mint",
        side=side,
        wallet=wallet,
        market_cap_sol=Decimal(market_cap),
        event_timestamp=BASE + timedelta(seconds=offset),
        received_at=BASE + timedelta(seconds=offset),
    )


class _ScalarResult:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self._rows = rows

    def scalars(self) -> "_ScalarResult":
        return self

    def all(self) -> list[SimpleNamespace]:
        return self._rows


class _FinalizationSession:
    def __init__(
        self,
        candidates: list[SimpleNamespace],
        events: list[SimpleNamespace],
    ) -> None:
        self._results = [_ScalarResult(candidates), _ScalarResult(events)]
        self.statements: list[object] = []
        self.commits = 0

    async def execute(self, statement: object) -> Optional[_ScalarResult]:
        self.statements.append(statement)
        if self._results:
            return self._results.pop(0)
        return None

    async def commit(self) -> None:
        self.commits += 1


def test_immature_non_migrated_token_is_not_finalizable() -> None:
    labels = compute_outcome_labels(
        token(),
        [],
        now=BASE + timedelta(seconds=100),
        horizon_seconds=3600,
    )

    assert labels is None


def test_mature_non_migrated_token_is_labeled_not_graduated() -> None:
    labels = compute_outcome_labels(
        token(),
        [],
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.graduated is False
    # No trade data observed -> movement labels stay unknown rather than fabricated.
    assert labels.peak_market_cap_sol is None
    assert labels.max_drawdown is None
    assert labels.return_2x is None
    assert labels.rugged is None
    assert labels.dev_sold_early is None


def test_immature_migrated_token_keeps_rich_labels_provisional() -> None:
    grad_time = BASE + timedelta(seconds=120)
    labels = compute_outcome_labels(
        token(migrated=True, migrated_at=grad_time),
        [],
        now=BASE + timedelta(seconds=180),
        horizon_seconds=3600,
    )

    assert labels is None


def test_mature_migrated_token_is_graduated() -> None:
    grad_time = BASE + timedelta(seconds=120)
    labels = compute_outcome_labels(
        token(migrated=True, migrated_at=grad_time),
        [],
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.graduated is True
    assert labels.graduated_at == grad_time


def test_peak_drawdown_and_returns_from_trade_series() -> None:
    events = [
        trade("buy", "a", "90", 10),  # 3x peak
        trade("buy", "b", "60", 20),
        trade("sell", "c", "30", 30),  # back to initial
    ]
    labels = compute_outcome_labels(
        token(initial="30"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.peak_market_cap_sol == Decimal("90")
    assert labels.return_2x is True
    assert labels.return_5x is False
    # Peak 90 -> trough 30 is a 2/3 drawdown, below the 0.85 rug threshold.
    assert labels.max_drawdown == Decimal("60") / Decimal("90")
    assert labels.rugged is False


def test_rich_labels_ignore_events_after_the_evidence_horizon() -> None:
    events = [
        trade("buy", "a", "60", 120),
        trade("buy", "late", "300", 4000),
    ]
    labels = compute_outcome_labels(
        token(initial="30"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.peak_market_cap_sol == Decimal("60")


def test_rug_is_flagged_on_severe_collapse() -> None:
    events = [
        trade("buy", "a", "100", 10),
        trade("sell", "b", "5", 60),  # 95% collapse
    ]
    labels = compute_outcome_labels(
        token(initial="30"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.rugged is True
    assert labels.max_drawdown >= Decimal("0.85")


def test_early_dev_sell_is_flagged() -> None:
    events = [
        trade("buy", "a", "40", 10),
        trade("sell", "dev", "35", 60),  # creator sells within early window
    ]
    labels = compute_outcome_labels(
        token(initial="30", creator="dev"),
        events,
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert labels is not None
    assert labels.dev_sold_early is True


async def test_finalizer_selects_and_enriches_provisional_migration() -> None:
    grad_time = BASE + timedelta(seconds=120)
    migrated = token(migrated=True, migrated_at=grad_time)
    events = [
        trade("buy", "buyer", "90", 30),
        trade("sell", "dev", "60", 60),
    ]
    session = _FinalizationSession([migrated], events)

    finalized = await finalize_due_outcomes(
        session,  # type: ignore[arg-type]
        now=BASE + timedelta(seconds=7200),
        horizon_seconds=3600,
    )

    assert finalized == 1
    assert session.commits == 1

    candidate_sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "outcomes.mint IS NULL" in candidate_sql
    assert "outcomes.label_finalized_at IS NULL" in candidate_sql
    assert "tokens.migrated IS true" in candidate_sql
    assert "FOR UPDATE OF tokens" in candidate_sql

    upsert = session.statements[2].compile(dialect=postgresql.dialect())
    assert upsert.params["graduated"] is True
    assert upsert.params["graduated_at"] == grad_time
    assert upsert.params["peak_market_cap_sol"] == Decimal("90")
    assert upsert.params["dev_sold_early"] is True
    assert upsert.params["label_finalized_at"] == BASE + timedelta(seconds=7200)


async def test_finalizer_still_creates_mature_negative_outcome() -> None:
    mature = token(first_seen=BASE - timedelta(seconds=7200))
    session = _FinalizationSession([mature], [])
    finalized_at = BASE

    finalized = await finalize_due_outcomes(
        session,  # type: ignore[arg-type]
        now=finalized_at,
        horizon_seconds=3600,
    )

    assert finalized == 1
    assert session.commits == 1
    upsert = session.statements[2].compile(dialect=postgresql.dialect())
    assert upsert.params["graduated"] is False
    assert upsert.params["graduated_at"] is None
    assert upsert.params["label_finalized_at"] == finalized_at
