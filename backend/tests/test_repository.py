from datetime import datetime, timezone

from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.events import EventType, NormalizedEvent


class _CaptureSession:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def execute(self, statement: object) -> None:
        self.statements.append(statement)


async def test_migration_upsert_records_provisional_positive_outcome() -> None:
    received_at = datetime(2026, 8, 15, 12, 0, tzinfo=timezone.utc)
    migrated_at = datetime(2026, 8, 15, 11, 59, 58, tzinfo=timezone.utc)
    event = NormalizedEvent(
        event_type=EventType.MIGRATION,
        mint="mint",
        source="pumpportal",
        received_at=received_at,
        chain_timestamp=migrated_at,
        amm_pool="pool",
    )
    session = _CaptureSession()

    await EventRepository(session)._mark_migrated(event)  # type: ignore[arg-type]

    assert len(session.statements) == 2
    token_upsert = session.statements[0].compile(dialect=postgresql.dialect())
    assert token_upsert.params["migrated"] is True
    assert token_upsert.params["migrated_at"] == migrated_at

    outcome_upsert = session.statements[1].compile(dialect=postgresql.dialect())
    assert outcome_upsert.params["graduated"] is True
    assert outcome_upsert.params["graduated_at"] == migrated_at
    assert outcome_upsert.params["label_finalized_at"] is None
    assert "tokens.migrated_at" in str(token_upsert)
    assert "outcomes.graduated_at" in str(outcome_upsert)
    # A late migration resets a finalized negative, while a duplicate migration
    # leaves an already-enriched positive outcome intact.
    assert "outcomes.graduated IS false" in str(outcome_upsert)
    assert "ELSE outcomes.label_finalized_at" in str(outcome_upsert)
