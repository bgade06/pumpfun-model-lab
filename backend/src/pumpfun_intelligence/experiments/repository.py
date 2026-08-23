"""PostgreSQL persistence for immutable training requests and lifecycle events."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    IngestionCoverage,
    TokenEvent,
    TrainingRun,
    TrainingRunEvent,
)
from pumpfun_intelligence.experiments.domain import (
    TrainingRunStage,
    TrainingRunStatus,
    lifecycle_rejection_reason,
)
from pumpfun_intelligence.experiments.lease import TrainingRunLease


class IdempotencyConflictError(Exception):
    """The request key already identifies a different immutable specification."""


@dataclass(frozen=True)
class TrainingRunCreateResult:
    run: TrainingRun
    replayed: bool


@dataclass(frozen=True)
class SourceSnapshot:
    event_id_cutoff: int
    watermark_received_at: datetime | None
    coverage_manifest: list[dict[str, Any]]


@dataclass(frozen=True)
class LockedTrainingRun:
    """Capability proving a lease was fenced in this repository transaction."""

    run: TrainingRun
    lease: TrainingRunLease
    _repository_token: object = field(repr=False, compare=False)
    _transaction: object = field(repr=False, compare=False)


class TrainingRunRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID | None = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self._lock_token = object()

    async def capture_source_snapshot(
        self,
        *,
        data_cutoff_at: datetime,
    ) -> SourceSnapshot:
        """Freeze the committed event prefix and provider coverage in one transaction."""

        # Prevent an insert or heartbeat from crossing the source snapshot boundary.
        await self.session.execute(
            text("LOCK TABLE token_events, ingestion_coverage IN SHARE MODE")
        )
        result = await self.session.execute(
            select(func.max(TokenEvent.id), func.max(TokenEvent.received_at)).where(
                TokenEvent.received_at <= data_cutoff_at
            )
        )
        event_id, received_at = result.one()
        coverage_rows = (
            await self.session.scalars(
                select(IngestionCoverage)
                .where(IngestionCoverage.connected_at <= data_cutoff_at)
                .order_by(IngestionCoverage.connected_at, IngestionCoverage.id)
            )
        ).all()
        coverage_manifest = []
        for row in coverage_rows:
            covered_until = min(
                row.disconnected_at or row.last_heartbeat_at,
                data_cutoff_at,
            )
            coverage_manifest.append(
                {
                    "source": row.source,
                    "stream": row.stream,
                    "connected_at": row.connected_at.isoformat(),
                    "covered_until": covered_until.isoformat(),
                    "end_reason": row.end_reason,
                }
            )
        return SourceSnapshot(
            event_id_cutoff=int(event_id or 0),
            watermark_received_at=received_at,
            coverage_manifest=coverage_manifest,
        )

    async def create_or_get(
        self,
        *,
        run_id: UUID,
        client_request_id: UUID,
        normalized_spec: dict[str, Any],
        spec_hash: str,
        data_cutoff_at: datetime,
        source_event_id_cutoff: int,
        source_watermark_received_at: datetime | None,
        source_coverage_manifest: list[dict[str, Any]],
        actor: str,
    ) -> TrainingRunCreateResult:
        """Insert once by client key, returning the original run on an exact replay."""
        if self.workspace_id is None:
            raise RuntimeError("unscoped worker repositories cannot create training runs")

        statement = (
            insert(TrainingRun)
            .values(
                id=run_id,
                workspace_id=self.workspace_id,
                client_request_id=client_request_id,
                name=normalized_spec["name"],
                status=TrainingRunStatus.QUEUED.value,
                stage=TrainingRunStage.QUEUED.value,
                progress=0,
                normalized_spec=normalized_spec,
                spec_hash=spec_hash,
                spec_version=normalized_spec["schema_version"],
                feature_catalog_version=normalized_spec["feature_catalog_version"],
                feature_schema_version=normalized_spec["feature_schema_version"],
                data_cutoff_at=data_cutoff_at,
                source_event_id_cutoff=source_event_id_cutoff,
                source_watermark_received_at=source_watermark_received_at,
                source_coverage_manifest=source_coverage_manifest,
                completion_contract_version="model_artifact_v1",
                attempt_count=0,
            )
            .on_conflict_do_nothing(
                index_elements=[TrainingRun.workspace_id, TrainingRun.client_request_id]
            )
            .returning(TrainingRun)
        )
        created = (await self.session.execute(statement)).scalar_one_or_none()
        if created is not None:
            self.session.add(
                TrainingRunEvent(
                    training_run_id=created.id,
                    event_type="created",
                    from_status=None,
                    to_status=TrainingRunStatus.QUEUED.value,
                    stage=TrainingRunStage.QUEUED.value,
                    actor=actor,
                    message="Training run accepted",
                    details={"spec_hash": spec_hash},
                )
            )
            await self.session.commit()
            await self.session.refresh(created)
            return TrainingRunCreateResult(run=created, replayed=False)

        existing = await self.session.scalar(
            select(TrainingRun).where(
                TrainingRun.workspace_id == self.workspace_id,
                TrainingRun.client_request_id == client_request_id,
            )
        )
        if existing is None or existing.spec_hash != spec_hash:
            await self.session.rollback()
            raise IdempotencyConflictError(str(client_request_id))
        await self.session.commit()
        return TrainingRunCreateResult(run=existing, replayed=True)

    async def get(self, run_id: UUID, *, for_update: bool = False) -> Optional[TrainingRun]:
        filters = [TrainingRun.id == run_id]
        if self.workspace_id is not None:
            filters.append(TrainingRun.workspace_id == self.workspace_id)
        statement = select(TrainingRun).where(*filters)
        if for_update:
            statement = statement.with_for_update()
        return await self.session.scalar(statement)

    async def get_owned(self, lease: TrainingRunLease) -> Optional[TrainingRun]:
        """Lock the live row only when the caller still owns its fencing attempt."""

        filters = [
            TrainingRun.id == lease.run_id,
            TrainingRun.status == TrainingRunStatus.RUNNING.value,
            TrainingRun.worker_id == lease.worker_id,
            TrainingRun.attempt_count == lease.attempt_count,
            TrainingRun.lease_expires_at > func.clock_timestamp(),
        ]
        if self.workspace_id is not None:
            filters.append(TrainingRun.workspace_id == self.workspace_id)
        return await self.session.scalar(select(TrainingRun).where(*filters).with_for_update())

    async def get_owned_lock(
        self,
        lease: TrainingRunLease,
    ) -> LockedTrainingRun | None:
        """Return proof that this transaction locked the current fencing attempt."""

        run = await self.get_owned(lease)
        if run is None:
            return None
        transaction = self.session.sync_session.get_transaction()
        if transaction is None:
            raise RuntimeError("owned row lock requires an active transaction")
        return LockedTrainingRun(
            run=run,
            lease=lease,
            _repository_token=self._lock_token,
            _transaction=transaction,
        )

    def owns_lock(self, locked: LockedTrainingRun) -> bool:
        """Accept only a live lock capability issued by this repository."""

        if not isinstance(locked, LockedTrainingRun):
            return False
        transaction = self.session.sync_session.get_transaction()
        return (
            locked._repository_token is self._lock_token
            and transaction is locked._transaction
            and transaction is not None
            and transaction.is_active
        )

    async def list_runs(
        self,
        *,
        status: Optional[TrainingRunStatus],
        limit: int,
        offset: int,
    ) -> tuple[list[TrainingRun], int]:
        filters = []
        if self.workspace_id is not None:
            filters.append(TrainingRun.workspace_id == self.workspace_id)
        if status is not None:
            filters.append(TrainingRun.status == status.value)

        rows = await self.session.scalars(
            select(TrainingRun)
            .where(*filters)
            .order_by(TrainingRun.created_at.desc(), TrainingRun.id.desc())
            .offset(offset)
            .limit(limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(TrainingRun).where(*filters)
        )
        return list(rows.all()), int(total or 0)

    async def events(self, run_id: UUID) -> list[TrainingRunEvent]:
        rows = await self.session.scalars(
            select(TrainingRunEvent)
            .where(TrainingRunEvent.training_run_id == run_id)
            .order_by(TrainingRunEvent.created_at.asc(), TrainingRunEvent.id.asc())
        )
        return list(rows.all())

    async def apply_transition(
        self,
        run: TrainingRun,
        *,
        target: TrainingRunStatus,
        stage: TrainingRunStage,
        progress: Decimal,
        dataset_summary: Optional[dict[str, Any]],
        error: Optional[dict[str, Any]],
        now: datetime,
        actor: str,
        message: Optional[str],
        commit: bool = True,
    ) -> TrainingRun:
        current = TrainingRunStatus(run.status)
        current_stage = TrainingRunStage(run.stage)
        rejection = lifecycle_rejection_reason(
            current_status=current,
            current_stage=current_stage,
            target_status=target,
            target_stage=stage,
            current_progress=run.progress,
            target_progress=progress,
            error_provided=error is not None,
            error_has_details=bool(error),
            dataset_summary_updated=dataset_summary is not None,
        )
        if rejection is not None:
            rejection_message = (
                f"Transition rejected: {current.value}/{current_stage.value} to "
                f"{target.value}/{stage.value}: {rejection}"
            )
            await self.record_rejected_transition(
                run,
                target=target,
                stage=stage,
                actor=actor,
                message=rejection_message,
            )
            raise ValueError(rejection_message)

        previous = current.value
        previous_stage = current_stage.value
        run.status = target.value
        run.stage = stage.value
        run.progress = progress
        run.updated_at = now
        if dataset_summary is not None:
            run.dataset_summary = dataset_summary
        if error is not None:
            run.error = error
        if target is TrainingRunStatus.RUNNING and run.started_at is None:
            run.started_at = now
        if target in {
            TrainingRunStatus.SUCCEEDED,
            TrainingRunStatus.FAILED,
            TrainingRunStatus.CANCELLED,
        }:
            run.completed_at = now
            run.worker_id = None
            run.lease_expires_at = None
            run.heartbeat_at = None
        if target is TrainingRunStatus.SUCCEEDED:
            run.progress = 1

        if previous != target.value:
            event_type = "status_changed"
        elif previous_stage != stage.value:
            event_type = "stage_changed"
        else:
            event_type = "run_updated"
        self.session.add(
            TrainingRunEvent(
                training_run_id=run.id,
                event_type=event_type,
                from_status=previous,
                to_status=target.value,
                stage=stage.value,
                actor=actor,
                message=message,
                details={
                    "from_stage": previous_stage,
                    "requested_stage": stage.value,
                    "progress": str(run.progress),
                },
            )
        )
        if commit:
            await self.session.commit()
            await self.session.refresh(run)
        else:
            await self.session.flush()
        return run

    async def record_rejected_transition(
        self,
        run: TrainingRun,
        *,
        target: TrainingRunStatus,
        stage: TrainingRunStage,
        actor: str,
        message: str,
        commit: bool = True,
    ) -> None:
        self.session.add(
            TrainingRunEvent(
                training_run_id=run.id,
                event_type="transition_rejected",
                from_status=run.status,
                to_status=target.value,
                stage=stage.value,
                actor=actor,
                message=message,
                details={
                    "from_stage": run.stage,
                    "requested_stage": stage.value,
                },
            )
        )
        if commit:
            await self.session.commit()
        else:
            await self.session.flush()
