"""PostgreSQL row leases for durable training workers."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.domain import (
    TrainingRunStage,
    TrainingRunStatus,
)
from pumpfun_intelligence.experiments.lease import TrainingRunLease


class LeaseLostError(RuntimeError):
    """The caller no longer owns an unexpired run lease."""


@dataclass(frozen=True)
class ClaimedTrainingRun:
    run: TrainingRun
    lease: TrainingRunLease
    reclaimed: bool


@dataclass(frozen=True)
class RetryScheduleResult:
    run: TrainingRun
    exhausted: bool


class TrainingRunLeaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim_next(
        self,
        *,
        worker_id: str,
        lease_duration: timedelta,
        max_attempts: int,
    ) -> ClaimedTrainingRun | None:
        """Claim one due run without blocking concurrent workers."""

        _validate_worker_options(worker_id, lease_duration, max_attempts)
        while True:
            run = await self.session.scalar(self._claimable_statement())
            if run is None:
                await self.session.rollback()
                return None

            database_now = await self._database_now()
            if run.attempt_count >= max_attempts:
                self._terminalize_exhausted(
                    run,
                    at=database_now,
                    actor=worker_id,
                    last_error=None,
                )
                await self.session.commit()
                continue

            previous_status = run.status
            previous_worker_id = run.worker_id
            previous_lease_expires_at = run.lease_expires_at
            reclaimed = previous_status == TrainingRunStatus.RUNNING.value

            if previous_status == TrainingRunStatus.QUEUED.value:
                run.status = TrainingRunStatus.RUNNING.value
                run.stage = TrainingRunStage.PREPARING_DATASET.value
                run.progress = max(Decimal(run.progress), Decimal("0.0100"))
                run.started_at = run.started_at or database_now

            run.attempt_count += 1
            run.worker_id = worker_id
            run.heartbeat_at = database_now
            run.lease_expires_at = database_now + lease_duration
            run.next_attempt_at = database_now
            run.updated_at = database_now
            self.session.add(
                TrainingRunEvent(
                    training_run_id=run.id,
                    event_type="lease_reclaimed" if reclaimed else "claimed",
                    from_status=previous_status,
                    to_status=run.status,
                    stage=run.stage,
                    actor=worker_id,
                    message="Training run lease acquired",
                    details={
                        "attempt_count": run.attempt_count,
                        "previous_worker_id": previous_worker_id,
                        "previous_lease_expires_at": _iso(previous_lease_expires_at),
                    },
                )
            )
            await self.session.commit()
            await self.session.refresh(run)
            return ClaimedTrainingRun(
                run=run,
                lease=TrainingRunLease(
                    run_id=run.id,
                    worker_id=worker_id,
                    attempt_count=run.attempt_count,
                ),
                reclaimed=reclaimed,
            )

    async def heartbeat(
        self,
        lease: TrainingRunLease,
        *,
        lease_duration: timedelta,
    ) -> datetime:
        """Extend only the caller's current, unexpired lease."""

        if lease_duration <= timedelta(0):
            raise ValueError("lease_duration must be positive")
        database_now = func.clock_timestamp()
        statement = (
            update(TrainingRun)
            .where(*self._ownership_filters(lease, require_unexpired=True))
            .values(
                heartbeat_at=database_now,
                lease_expires_at=database_now + lease_duration,
            )
            .returning(TrainingRun.lease_expires_at)
        )
        expires_at = (await self.session.execute(statement)).scalar_one_or_none()
        if expires_at is None:
            await self.session.rollback()
            raise LeaseLostError(str(lease.run_id))
        await self.session.commit()
        return expires_at

    async def lock_owned(self, lease: TrainingRunLease) -> TrainingRun:
        """Lock the run after verifying the fencing attempt and lease expiry."""

        run = await self.session.scalar(
            select(TrainingRun)
            .where(*self._ownership_filters(lease, require_unexpired=True))
            .with_for_update()
        )
        if run is None:
            await self.session.rollback()
            raise LeaseLostError(str(lease.run_id))
        return run

    async def schedule_retry(
        self,
        lease: TrainingRunLease,
        *,
        next_attempt_at: datetime,
        error: dict[str, Any],
        max_attempts: int,
    ) -> RetryScheduleResult:
        """Release owned work for retry or fail it after the final attempt."""

        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if not error:
            raise ValueError("retry error details must not be empty")
        retry_at = _as_utc(next_attempt_at)
        run = await self.lock_owned(lease)
        database_now = await self._database_now()

        if run.attempt_count >= max_attempts:
            self._terminalize_exhausted(
                run,
                at=database_now,
                actor=lease.worker_id,
                last_error=error,
            )
            await self.session.commit()
            await self.session.refresh(run)
            return RetryScheduleResult(run=run, exhausted=True)

        run.worker_id = None
        run.heartbeat_at = None
        run.lease_expires_at = None
        run.next_attempt_at = retry_at
        run.updated_at = database_now
        self.session.add(
            TrainingRunEvent(
                training_run_id=run.id,
                event_type="retry_scheduled",
                from_status=run.status,
                to_status=run.status,
                stage=run.stage,
                actor=lease.worker_id,
                message="Training run retry scheduled",
                details={
                    "attempt_count": run.attempt_count,
                    "next_attempt_at": retry_at.isoformat(),
                    "error": error,
                },
            )
        )
        await self.session.commit()
        await self.session.refresh(run)
        return RetryScheduleResult(run=run, exhausted=False)

    @staticmethod
    def _ownership_filters(
        lease: TrainingRunLease,
        *,
        require_unexpired: bool,
    ) -> tuple[Any, ...]:
        filters = (
            TrainingRun.id == lease.run_id,
            TrainingRun.status == TrainingRunStatus.RUNNING.value,
            TrainingRun.worker_id == lease.worker_id,
            TrainingRun.attempt_count == lease.attempt_count,
        )
        if require_unexpired:
            return (*filters, TrainingRun.lease_expires_at > func.clock_timestamp())
        return filters

    @staticmethod
    def _claimable_statement():
        database_now = func.clock_timestamp()
        available = TrainingRun.next_attempt_at <= database_now
        queued = TrainingRun.status == TrainingRunStatus.QUEUED.value
        recoverable = and_(
            TrainingRun.status == TrainingRunStatus.RUNNING.value,
            or_(
                TrainingRun.worker_id.is_(None),
                TrainingRun.lease_expires_at <= database_now,
            ),
        )
        return (
            select(TrainingRun)
            .where(available, or_(queued, recoverable))
            .order_by(
                case((TrainingRun.status == TrainingRunStatus.RUNNING.value, 0), else_=1),
                TrainingRun.next_attempt_at,
                TrainingRun.created_at,
                TrainingRun.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )

    async def _database_now(self) -> datetime:
        value = await self.session.scalar(select(func.clock_timestamp()))
        if value is None:
            raise RuntimeError("database did not return its current timestamp")
        return _as_utc(value)

    def _terminalize_exhausted(
        self,
        run: TrainingRun,
        *,
        at: datetime,
        actor: str,
        last_error: dict[str, Any] | None,
    ) -> None:
        previous_status = run.status
        previous_stage = run.stage
        error = {
            "code": "worker_attempts_exhausted",
            "retryable": False,
            "attempt_count": run.attempt_count,
        }
        if last_error is not None:
            error["last_error"] = last_error
        run.status = TrainingRunStatus.FAILED.value
        run.stage = TrainingRunStage.FAILED.value
        run.error = error
        run.worker_id = None
        run.heartbeat_at = None
        run.lease_expires_at = None
        run.updated_at = at
        run.completed_at = at
        self.session.add(
            TrainingRunEvent(
                training_run_id=run.id,
                event_type="attempts_exhausted",
                from_status=previous_status,
                to_status=run.status,
                stage=run.stage,
                actor=actor,
                message="Training run exhausted its worker attempts",
                details={
                    "from_stage": previous_stage,
                    "attempt_count": run.attempt_count,
                    "last_error": last_error,
                },
            )
        )


def _validate_worker_options(
    worker_id: str,
    lease_duration: timedelta,
    max_attempts: int,
) -> None:
    if not worker_id or len(worker_id) > 128:
        raise ValueError("worker_id must contain between 1 and 128 characters")
    if lease_duration <= timedelta(0):
        raise ValueError("lease_duration must be positive")
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
