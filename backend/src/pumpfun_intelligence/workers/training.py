"""Durable orchestration for one fenced model-training attempt."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from pumpfun_intelligence.experiments.dataset_repository import (
    DatasetIdentityConflictError,
    TrainingDatasetRepository,
)
from pumpfun_intelligence.experiments.dataset_service import (
    DatasetBuildService,
    DatasetBuildStateError,
)
from pumpfun_intelligence.experiments.domain import TrainingRunStage
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.service import (
    InvalidTrainingRunTransitionError,
    TrainingRunLeaseLostError,
    TrainingRunNotFoundError,
    TrainingRunService,
)
from pumpfun_intelligence.training.artifact_store import (
    ArtifactIdentityConflictError,
    ArtifactWriteService,
)
from pumpfun_intelligence.training.contracts import (
    NumericalTrainingError,
    TrainingContractError,
)
from pumpfun_intelligence.training.input_repository import TrainingInputRepository
from pumpfun_intelligence.training.registry import trainer_for
from pumpfun_intelligence.workers.repository import (
    ClaimedTrainingRun,
    LeaseLostError,
    TrainingRunLeaseRepository,
)

logger = logging.getLogger(__name__)


class HeartbeatUnavailableError(ConnectionError):
    """Lease ownership became uncertain because its heartbeat failed."""


@dataclass(frozen=True)
class WorkerFailure:
    code: str
    retryable: bool
    exception_type: str
    message: str

    def as_payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "exception_type": self.exception_type,
            "message": self.message,
        }


class TrainingWorker:
    def __init__(
        self,
        database: Any,
        settings: Any,
        *,
        worker_id: str,
        lease_repository_factory: Callable[[Any], Any] = TrainingRunLeaseRepository,
        dataset_service_factory: Callable[[Any], Any] | None = None,
        input_repository_factory: Callable[[Any], Any] = TrainingInputRepository,
        lifecycle_factory: Callable[[Any], Any] | None = None,
        artifact_service_factory: Callable[[Any], Any] = ArtifactWriteService,
        trainer_resolver: Callable[[str], Any] = trainer_for,
        run_sync: Callable[..., Any] = asyncio.to_thread,
        sleep: Callable[[float], Any] = asyncio.sleep,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.worker_id = worker_id
        self.lease_repository_factory = lease_repository_factory
        self.dataset_service_factory = dataset_service_factory or _dataset_service
        self.input_repository_factory = input_repository_factory
        self.lifecycle_factory = lifecycle_factory or _lifecycle
        self.artifact_service_factory = artifact_service_factory
        self.trainer_resolver = trainer_resolver
        self.run_sync = run_sync
        self.sleep = sleep
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    async def run_forever(self) -> None:
        """Poll PostgreSQL continuously; process termination leaves leases recoverable."""

        while True:
            try:
                worked = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("training worker polling failed")
                worked = False
            if not worked:
                await self.sleep(self.settings.training_worker_poll_seconds)

    async def run_once(self) -> bool:
        """Claim and process at most one durable run."""

        async with self.database.sessions() as session:
            claimed = await self.lease_repository_factory(session).claim_next(
                worker_id=self.worker_id,
                lease_duration=timedelta(seconds=self.settings.training_worker_lease_seconds),
                max_attempts=self.settings.training_worker_max_attempts,
            )
        if claimed is None:
            return False
        logger.info(
            "training run claimed: run_id=%s attempt=%s stage=%s",
            claimed.run.id,
            claimed.lease.attempt_count,
            claimed.run.stage,
        )
        await self._process_claim(claimed)
        return True

    async def _process_claim(self, claimed: ClaimedTrainingRun) -> None:
        heartbeat = asyncio.create_task(
            self._heartbeat_loop(claimed.lease),
            name=f"training-heartbeat:{claimed.run.id}",
        )
        work = asyncio.create_task(
            self._execute_claim(claimed),
            name=f"training-run:{claimed.run.id}",
        )
        try:
            done, _ = await asyncio.wait(
                {heartbeat, work},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat in done:
                work.cancel()
                with suppress(asyncio.CancelledError):
                    await work
                await heartbeat
            await work
            logger.info(
                "training run completed: run_id=%s attempt=%s",
                claimed.run.id,
                claimed.lease.attempt_count,
            )
        except asyncio.CancelledError:
            raise
        except (LeaseLostError, TrainingRunLeaseLostError):
            return
        except Exception as exc:
            await _cancel(heartbeat)
            await self._handle_failure(claimed.lease, exc)
        finally:
            await _cancel(heartbeat)
            await _cancel(work)

    async def _execute_claim(self, claimed: ClaimedTrainingRun) -> None:
        lease = claimed.lease
        if claimed.run.stage == TrainingRunStage.PREPARING_DATASET.value:
            async with self.database.sessions() as session:
                await self.dataset_service_factory(session).build(
                    claimed.run.id,
                    lease=lease,
                    actor=self.worker_id,
                )

        async with self.database.sessions() as session:
            await self.lease_repository_factory(session).lock_owned(lease)
            material = await self.input_repository_factory(session).load(claimed.run.id)

        if material.run.id != lease.run_id:
            raise TrainingContractError("training material belongs to a different run")
        try:
            stage = TrainingRunStage(material.run.stage)
        except ValueError as exc:
            raise TrainingContractError("training run has an unsupported stage") from exc
        if stage not in {
            TrainingRunStage.TRAINING,
            TrainingRunStage.EVALUATING,
            TrainingRunStage.PERSISTING_ARTIFACT,
        }:
            raise TrainingContractError(f"training cannot resume from {stage.value}")

        family = material.run.normalized_spec["model"]["family"]
        trainer = self.trainer_resolver(family)
        output = await self.run_sync(
            trainer.train,
            material.input_dataset,
            material.config,
        )

        if stage is TrainingRunStage.TRAINING:
            await self._advance(
                lease,
                stage=TrainingRunStage.EVALUATING,
                progress=0.7,
                message="Model fitted; evaluation finalized",
            )
        if stage in {TrainingRunStage.TRAINING, TrainingRunStage.EVALUATING}:
            await self._advance(
                lease,
                stage=TrainingRunStage.PERSISTING_ARTIFACT,
                progress=0.9,
                message="Evaluation finalized; persisting artifact",
            )

        async with self.database.sessions() as session:
            await self.artifact_service_factory(session).persist_and_complete(
                claimed.run.id,
                lease=lease,
                dataset=material.dataset,
                output=output,
                code_version=self.settings.model_code_version,
                actor=self.worker_id,
            )

    async def _advance(
        self,
        lease: TrainingRunLease,
        *,
        stage: TrainingRunStage,
        progress: float,
        message: str,
    ) -> None:
        async with self.database.sessions() as session:
            await self.lifecycle_factory(session).advance(
                lease.run_id,
                stage=stage,
                progress=progress,
                actor=self.worker_id,
                message=message,
                lease=lease,
            )

    async def _heartbeat_loop(self, lease: TrainingRunLease) -> None:
        while True:
            await self.sleep(self.settings.training_worker_heartbeat_seconds)
            try:
                async with self.database.sessions() as session:
                    await self.lease_repository_factory(session).heartbeat(
                        lease,
                        lease_duration=timedelta(
                            seconds=self.settings.training_worker_lease_seconds
                        ),
                    )
            except asyncio.CancelledError:
                raise
            except LeaseLostError:
                raise
            except Exception as exc:
                raise HeartbeatUnavailableError(
                    "training lease heartbeat could not be persisted"
                ) from exc

    async def _handle_failure(
        self,
        lease: TrainingRunLease,
        exc: Exception,
    ) -> None:
        failure = classify_worker_failure(exc)
        logger.warning(
            "training attempt failed: run_id=%s attempt=%s code=%s retryable=%s",
            lease.run_id,
            lease.attempt_count,
            failure.code,
            failure.retryable,
        )
        try:
            async with self.database.sessions() as session:
                if failure.retryable:
                    await self.lease_repository_factory(session).schedule_retry(
                        lease,
                        next_attempt_at=self.clock()
                        + timedelta(seconds=self.settings.training_worker_retry_seconds),
                        error=failure.as_payload(),
                        max_attempts=self.settings.training_worker_max_attempts,
                    )
                else:
                    await self.lifecycle_factory(session).fail(
                        lease.run_id,
                        error=failure.as_payload(),
                        actor=self.worker_id,
                        message="Training attempt failed",
                        lease=lease,
                    )
        except (LeaseLostError, TrainingRunLeaseLostError):
            return
        except Exception:
            # Ownership is uncertain; expiry permits safe recovery.
            logger.exception("training failure could not be persisted")


def classify_worker_failure(exc: Exception) -> WorkerFailure:
    """Separate deterministic contract failures from retryable infrastructure faults."""

    deterministic = (
        TrainingContractError,
        NumericalTrainingError,
        DatasetBuildStateError,
        DatasetIdentityConflictError,
        ArtifactIdentityConflictError,
        InvalidTrainingRunTransitionError,
        TrainingRunNotFoundError,
        IntegrityError,
    )
    transient = (
        HeartbeatUnavailableError,
        OperationalError,
        InterfaceError,
        SQLAlchemyTimeoutError,
        ConnectionError,
        TimeoutError,
        OSError,
    )
    if isinstance(exc, deterministic):
        code = "training_contract_error"
        retryable = False
    elif isinstance(exc, transient) or (isinstance(exc, DBAPIError) and exc.connection_invalidated):
        code = "training_infrastructure_error"
        retryable = True
    else:
        code = "unexpected_training_error"
        retryable = False
    if retryable:
        message = "transient training infrastructure failure"
    elif code == "unexpected_training_error":
        message = "unexpected internal training failure"
    else:
        message = str(exc)[:500] or type(exc).__name__
    return WorkerFailure(
        code=code,
        retryable=retryable,
        exception_type=type(exc).__name__,
        message=message,
    )


def _dataset_service(session: Any) -> DatasetBuildService:
    run_repository = TrainingRunRepository(session, workspace_id=None)
    return DatasetBuildService(
        run_repository,
        TrainingDatasetRepository(session, workspace_id=None),
        lifecycle=TrainingRunService(run_repository),
    )


def _lifecycle(session: Any) -> TrainingRunService:
    return TrainingRunService(TrainingRunRepository(session, workspace_id=None))


async def _cancel(task: asyncio.Task[Any]) -> None:
    if not task.done():
        task.cancel()
    with suppress(asyncio.CancelledError, Exception):
        await task
