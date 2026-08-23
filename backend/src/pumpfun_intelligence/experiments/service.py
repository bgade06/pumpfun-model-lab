"""Application service for validated, immutable training-run lifecycle operations."""

from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.domain import (
    TrainingRunStage,
    TrainingRunStatus,
    lifecycle_rejection_reason,
)
from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.experiments.repository import (
    LockedTrainingRun,
    TrainingRunCreateResult,
    TrainingRunRepository,
)
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.schemas import ValidationIssue
from pumpfun_intelligence.experiments.validation import validate_experiment_spec


class InvalidExperimentSpecError(Exception):
    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        super().__init__("experiment specification is not executable")


class TrainingRunNotFoundError(Exception):
    pass


class TrainingRunLeaseRequiredError(RuntimeError):
    """Worker lifecycle writes require a fenced lease."""


class TrainingRunLeaseLostError(RuntimeError):
    """The worker no longer owns the run attempt it tried to mutate."""


class InvalidTrainingRunTransitionError(Exception):
    def __init__(
        self,
        current: TrainingRunStatus,
        target: TrainingRunStatus,
        *,
        current_stage: TrainingRunStage,
        target_stage: TrainingRunStage,
        reason: str,
    ) -> None:
        self.current = current
        self.target = target
        self.current_stage = current_stage
        self.target_stage = target_stage
        self.reason = reason
        super().__init__(reason)


class TrainingRunService:
    def __init__(
        self,
        repository: TrainingRunRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    async def create(
        self,
        request: TrainingRunCreateRequest,
        *,
        actor: str = "api",
    ) -> TrainingRunCreateResult:
        data_cutoff_at = self.clock()
        validation = validate_experiment_spec(request.spec, as_of=data_cutoff_at)
        if not validation.valid:
            raise InvalidExperimentSpecError(validation.errors)

        normalized = validation.normalized_spec.model_dump(mode="json")
        spec_hash = fingerprint_json(normalized)
        source_snapshot = await self.repository.capture_source_snapshot(
            data_cutoff_at=data_cutoff_at
        )
        return await self.repository.create_or_get(
            run_id=uuid4(),
            client_request_id=request.client_request_id,
            normalized_spec=normalized,
            spec_hash=spec_hash,
            data_cutoff_at=data_cutoff_at,
            source_event_id_cutoff=source_snapshot.event_id_cutoff,
            source_watermark_received_at=source_snapshot.watermark_received_at,
            source_coverage_manifest=source_snapshot.coverage_manifest,
            actor=actor,
        )

    async def list_runs(
        self,
        *,
        status: TrainingRunStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[list[TrainingRun], int]:
        return await self.repository.list_runs(status=status, limit=limit, offset=offset)

    async def detail(self, run_id: UUID) -> tuple[TrainingRun, list[TrainingRunEvent]]:
        run = await self.repository.get(run_id)
        if run is None:
            raise TrainingRunNotFoundError(str(run_id))
        return run, await self.repository.events(run_id)

    async def cancel(
        self,
        run_id: UUID,
        *,
        reason: str | None,
        actor: str = "api",
    ) -> TrainingRun:
        return await self.change_status(
            run_id,
            target=TrainingRunStatus.CANCELLED,
            stage=TrainingRunStage.CANCELLED,
            message=reason or "Training run cancelled",
            actor=actor,
        )

    async def advance(
        self,
        run_id: UUID,
        *,
        stage: TrainingRunStage,
        progress: Decimal | float,
        actor: str,
        lease: TrainingRunLease,
        message: str | None = None,
        dataset_summary: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> TrainingRun:
        """Advance a running worker through one ordered stage."""

        return await self.change_status(
            run_id,
            target=TrainingRunStatus.RUNNING,
            stage=stage,
            progress=progress,
            dataset_summary=dataset_summary,
            message=message,
            actor=actor,
            lease=lease,
            commit=commit,
        )

    async def fail(
        self,
        run_id: UUID,
        *,
        error: dict[str, Any],
        actor: str,
        lease: TrainingRunLease,
        message: str | None = None,
        commit: bool = True,
    ) -> TrainingRun:
        """Finish a running job with structured failure details."""

        return await self.change_status(
            run_id,
            target=TrainingRunStatus.FAILED,
            stage=TrainingRunStage.FAILED,
            error=error,
            message=message or "Training run failed",
            actor=actor,
            lease=lease,
            commit=commit,
        )

    async def change_status(
        self,
        run_id: UUID,
        *,
        target: TrainingRunStatus,
        stage: TrainingRunStage,
        message: str | None,
        actor: str,
        progress: Decimal | float | None = None,
        dataset_summary: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        lease: TrainingRunLease | None = None,
        commit: bool = True,
    ) -> TrainingRun:
        """Guard and audit every worker/API lifecycle transition."""

        if target is not TrainingRunStatus.CANCELLED and lease is None:
            raise TrainingRunLeaseRequiredError(str(run_id))
        if lease is not None and lease.run_id != run_id:
            raise TrainingRunLeaseLostError(str(run_id))

        run = (
            await self.repository.get_owned(lease)
            if lease is not None
            else await self.repository.get(run_id, for_update=True)
        )
        if run is None:
            if lease is not None:
                raise TrainingRunLeaseLostError(str(run_id))
            raise TrainingRunNotFoundError(str(run_id))

        return await self._change_loaded_status(
            run,
            target=target,
            stage=stage,
            message=message,
            actor=actor,
            progress=progress,
            dataset_summary=dataset_summary,
            error=error,
            commit=commit,
        )

    async def change_locked_status(
        self,
        locked: LockedTrainingRun,
        *,
        target: TrainingRunStatus,
        stage: TrainingRunStage,
        message: str | None,
        actor: str,
        progress: Decimal | float | None = None,
        dataset_summary: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> TrainingRun:
        """Transition a run whose live lease was verified before taking its row lock."""

        if not self.repository.owns_lock(locked):
            raise TrainingRunLeaseLostError("invalid lock capability")
        run = locked.run
        lease = locked.lease
        if (
            run.id != lease.run_id
            or run.status != TrainingRunStatus.RUNNING.value
            or run.worker_id != lease.worker_id
            or run.attempt_count != lease.attempt_count
        ):
            raise TrainingRunLeaseLostError(str(lease.run_id))
        return await self._change_loaded_status(
            run,
            target=target,
            stage=stage,
            message=message,
            actor=actor,
            progress=progress,
            dataset_summary=dataset_summary,
            error=error,
            commit=commit,
        )

    async def _change_loaded_status(
        self,
        run: TrainingRun,
        *,
        target: TrainingRunStatus,
        stage: TrainingRunStage,
        message: str | None,
        actor: str,
        progress: Decimal | float | None,
        dataset_summary: dict[str, Any] | None,
        error: dict[str, Any] | None,
        commit: bool,
    ) -> TrainingRun:
        """Validate and apply a transition to an already loaded run."""

        current = TrainingRunStatus(run.status)
        current_stage = TrainingRunStage(run.stage)
        normalized_progress = (
            Decimal(str(progress)) if progress is not None else Decimal(run.progress)
        )
        payload_changed = (
            dataset_summary is not None and dataset_summary != run.dataset_summary
        ) or (error is not None and error != run.error)
        if (
            current is target
            and current_stage is stage
            and normalized_progress == run.progress
            and not payload_changed
        ):
            return run

        rejection = lifecycle_rejection_reason(
            current_status=current,
            current_stage=current_stage,
            target_status=target,
            target_stage=stage,
            current_progress=run.progress,
            target_progress=normalized_progress,
            error_provided=error is not None,
            error_has_details=bool(error),
            dataset_summary_updated=dataset_summary is not None,
        )

        if rejection is not None:
            message = (
                f"Transition rejected: {current.value}/{current_stage.value} to "
                f"{target.value}/{stage.value}: {rejection}"
            )
            await self.repository.record_rejected_transition(
                run,
                target=target,
                stage=stage,
                actor=actor,
                message=message,
                commit=commit,
            )
            raise InvalidTrainingRunTransitionError(
                current,
                target,
                current_stage=current_stage,
                target_stage=stage,
                reason=message,
            )

        return await self.repository.apply_transition(
            run,
            target=target,
            stage=stage,
            progress=normalized_progress,
            dataset_summary=dataset_summary,
            error=error,
            now=self.clock(),
            actor=actor,
            message=message,
            commit=commit,
        )
