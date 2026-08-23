"""Focused contracts for fenced PostgreSQL worker leases."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.workers.repository import (
    LeaseLostError,
    TrainingRunLeaseRepository,
)

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


class _ScalarResult:
    def __init__(self, value) -> None:
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Session:
    def __init__(self, *, scalar_values=(), execute_values=()) -> None:
        self.scalar_values = list(scalar_values)
        self.execute_values = list(execute_values)
        self.statements = []
        self.added = []
        self.commits = 0
        self.rollbacks = 0
        self.refreshes = 0

    async def scalar(self, statement):
        self.statements.append(statement)
        return self.scalar_values.pop(0)

    async def execute(self, statement):
        self.statements.append(statement)
        return _ScalarResult(self.execute_values.pop(0))

    def add(self, value) -> None:
        self.added.append(value)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, value) -> None:
        self.refreshes += 1


def _run(
    *,
    status: str = "queued",
    stage: str = "queued",
    attempt_count: int = 0,
    worker_id: str | None = None,
) -> TrainingRun:
    run = TrainingRun(
        id=uuid4(),
        status=status,
        stage=stage,
        progress=Decimal("0"),
        attempt_count=attempt_count,
        worker_id=worker_id,
        heartbeat_at=NOW if worker_id else None,
        lease_expires_at=NOW - timedelta(seconds=1) if worker_id else None,
        created_at=NOW - timedelta(minutes=1),
        updated_at=NOW - timedelta(minutes=1),
        started_at=None,
        completed_at=None,
        error=None,
    )
    run.next_attempt_at = NOW - timedelta(seconds=1)
    return run


def test_lease_handle_rejects_non_fencing_attempts() -> None:
    with pytest.raises(ValueError):
        TrainingRunLease(run_id=uuid4(), worker_id="worker-a", attempt_count=0)


def test_claim_query_uses_due_ordered_skip_locked_rows() -> None:
    statement = TrainingRunLeaseRepository._claimable_statement()
    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "FOR UPDATE SKIP LOCKED" in compiled
    assert "clock_timestamp()" in compiled
    assert "next_attempt_at" in compiled
    assert "lease_expires_at" in compiled
    assert "ORDER BY CASE" in compiled


async def test_claim_transitions_and_fences_a_queued_run() -> None:
    run = _run()
    session = _Session(scalar_values=[run, NOW])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    claimed = await repository.claim_next(
        worker_id="worker-a",
        lease_duration=timedelta(seconds=30),
        max_attempts=3,
    )

    assert claimed is not None
    assert claimed.reclaimed is False
    assert claimed.lease == TrainingRunLease(run.id, "worker-a", 1)
    assert run.status == "running"
    assert run.stage == "preparing_dataset"
    assert run.progress == Decimal("0.0100")
    assert run.worker_id == "worker-a"
    assert run.heartbeat_at == NOW
    assert run.lease_expires_at == NOW + timedelta(seconds=30)
    assert session.commits == session.refreshes == 1
    event = session.added[0]
    assert isinstance(event, TrainingRunEvent)
    assert event.event_type == "claimed"
    assert event.details["attempt_count"] == 1


async def test_reclaim_preserves_stage_and_increments_fence() -> None:
    run = _run(
        status="running",
        stage="evaluating",
        attempt_count=1,
        worker_id="dead-worker",
    )
    run.progress = Decimal("0.7000")
    session = _Session(scalar_values=[run, NOW])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    claimed = await repository.claim_next(
        worker_id="worker-b",
        lease_duration=timedelta(seconds=30),
        max_attempts=3,
    )

    assert claimed is not None
    assert claimed.reclaimed is True
    assert claimed.lease.attempt_count == 2
    assert run.stage == "evaluating"
    assert run.progress == Decimal("0.7000")
    assert session.added[0].event_type == "lease_reclaimed"
    assert session.added[0].details["previous_worker_id"] == "dead-worker"


async def test_claim_scan_terminalizes_an_expired_final_attempt() -> None:
    run = _run(
        status="running",
        stage="training",
        attempt_count=3,
        worker_id="dead-worker",
    )
    session = _Session(scalar_values=[run, NOW, None])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    claimed = await repository.claim_next(
        worker_id="worker-b",
        lease_duration=timedelta(seconds=30),
        max_attempts=3,
    )

    assert claimed is None
    assert run.status == run.stage == "failed"
    assert run.error["code"] == "worker_attempts_exhausted"
    assert session.added[0].event_type == "attempts_exhausted"
    assert session.commits == 1
    assert session.rollbacks == 1


async def test_heartbeat_is_fenced_and_uses_database_time() -> None:
    lease = TrainingRunLease(uuid4(), "worker-a", 2)
    expiry = NOW + timedelta(seconds=30)
    session = _Session(execute_values=[expiry])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    returned = await repository.heartbeat(
        lease,
        lease_duration=timedelta(seconds=30),
    )
    compiled = str(session.statements[0].compile(dialect=postgresql.dialect()))

    assert returned == expiry
    assert "clock_timestamp()" in compiled
    assert "attempt_count" in compiled
    assert "worker_id" in compiled
    assert "lease_expires_at > clock_timestamp()" in compiled
    assert session.commits == 1


async def test_stale_heartbeat_and_lock_are_rejected() -> None:
    lease = TrainingRunLease(uuid4(), "stale-worker", 1)
    heartbeat_session = _Session(execute_values=[None])
    heartbeat_repository = TrainingRunLeaseRepository(  # type: ignore[arg-type]
        heartbeat_session
    )
    with pytest.raises(LeaseLostError):
        await heartbeat_repository.heartbeat(
            lease,
            lease_duration=timedelta(seconds=30),
        )
    assert heartbeat_session.rollbacks == 1

    lock_session = _Session(scalar_values=[None])
    lock_repository = TrainingRunLeaseRepository(lock_session)  # type: ignore[arg-type]
    with pytest.raises(LeaseLostError):
        await lock_repository.lock_owned(lease)
    compiled = str(lock_session.statements[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in compiled
    assert "attempt_count" in compiled
    assert lock_session.rollbacks == 1


async def test_retry_releases_ownership_without_regressing_stage() -> None:
    run = _run(
        status="running",
        stage="training",
        attempt_count=1,
        worker_id="worker-a",
    )
    run.lease_expires_at = NOW + timedelta(seconds=30)
    lease = TrainingRunLease(run.id, "worker-a", 1)
    retry_at = NOW + timedelta(minutes=2)
    session = _Session(scalar_values=[run, NOW])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    result = await repository.schedule_retry(
        lease,
        next_attempt_at=retry_at,
        error={"code": "database_unavailable", "retryable": True},
        max_attempts=3,
    )

    assert result.exhausted is False
    assert run.status == "running"
    assert run.stage == "training"
    assert run.worker_id is run.heartbeat_at is run.lease_expires_at is None
    assert run.next_attempt_at == retry_at
    assert session.added[0].event_type == "retry_scheduled"
    assert session.added[0].details["error"]["retryable"] is True


async def test_final_retry_terminalizes_with_structured_error() -> None:
    run = _run(
        status="running",
        stage="persisting_artifact",
        attempt_count=3,
        worker_id="worker-a",
    )
    run.lease_expires_at = NOW + timedelta(seconds=30)
    lease = TrainingRunLease(run.id, "worker-a", 3)
    session = _Session(scalar_values=[run, NOW])
    repository = TrainingRunLeaseRepository(session)  # type: ignore[arg-type]

    result = await repository.schedule_retry(
        lease,
        next_attempt_at=NOW + timedelta(minutes=2),
        error={"code": "artifact_store_unavailable", "retryable": True},
        max_attempts=3,
    )

    assert result.exhausted is True
    assert run.status == run.stage == "failed"
    assert run.error == {
        "code": "worker_attempts_exhausted",
        "retryable": False,
        "attempt_count": 3,
        "last_error": {"code": "artifact_store_unavailable", "retryable": True},
    }
    assert run.worker_id is run.heartbeat_at is run.lease_expires_at is None
    assert run.completed_at == NOW
    assert session.added[0].event_type == "attempts_exhausted"
