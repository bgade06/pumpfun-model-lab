"""Focused orchestration tests for the standalone training worker."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from pumpfun_intelligence.db.models import TrainingRun
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.training.contracts import TrainingContractError
from pumpfun_intelligence.workers.repository import ClaimedTrainingRun, LeaseLostError
from pumpfun_intelligence.workers.training import (
    TrainingWorker,
    classify_worker_failure,
)


class _SessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class _Database:
    def sessions(self):
        return _SessionContext()


def _settings(*, heartbeat_seconds: float = 60) -> SimpleNamespace:
    return SimpleNamespace(
        training_worker_poll_seconds=1,
        training_worker_lease_seconds=30,
        training_worker_heartbeat_seconds=heartbeat_seconds,
        training_worker_max_attempts=3,
        training_worker_retry_seconds=10,
        model_code_version="test-code",
    )


def _claim(*, stage: str = "preparing_dataset") -> ClaimedTrainingRun:
    run = TrainingRun(
        id=uuid4(),
        status="running",
        stage=stage,
        attempt_count=1,
        worker_id="worker-a",
        normalized_spec={"model": {"family": "logistic_regression"}},
    )
    lease = TrainingRunLease(run.id, "worker-a", 1)
    return ClaimedTrainingRun(run=run, lease=lease, reclaimed=False)


class _LeaseRepository:
    def __init__(self, claimed=None, *, heartbeat_error=None) -> None:
        self.claimed = claimed
        self.heartbeat_error = heartbeat_error
        self.claim_calls = 0
        self.heartbeats = 0
        self.retries = []

    async def claim_next(self, **values):
        self.claim_calls += 1
        claimed, self.claimed = self.claimed, None
        return claimed

    async def lock_owned(self, lease):
        return lease

    async def heartbeat(self, lease, **values):
        self.heartbeats += 1
        if self.heartbeat_error is not None:
            raise self.heartbeat_error
        return None

    async def schedule_retry(self, lease, **values):
        self.retries.append((lease, values))


class _DatasetService:
    def __init__(self, run: TrainingRun) -> None:
        self.run = run
        self.calls = 0

    async def build(self, run_id, **values):
        self.calls += 1
        self.run.stage = "training"


class _InputRepository:
    def __init__(self, material) -> None:
        self.material = material

    async def load(self, run_id):
        return self.material


class _Lifecycle:
    def __init__(self, run: TrainingRun) -> None:
        self.run = run
        self.advances = []
        self.failures = []

    async def advance(self, run_id, **values):
        self.run.stage = values["stage"].value
        self.advances.append(values["stage"].value)

    async def fail(self, run_id, **values):
        self.run.status = self.run.stage = "failed"
        self.failures.append(values["error"])


class _ArtifactService:
    def __init__(self) -> None:
        self.calls = []

    async def persist_and_complete(self, run_id, **values):
        self.calls.append((run_id, values))


class _Trainer:
    def __init__(self, *, output=None, error=None) -> None:
        self.output = output or object()
        self.error = error

    def train(self, dataset, config):
        if self.error is not None:
            raise self.error
        return self.output


class _RunSync:
    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.calls = []

    async def __call__(self, function, *args):
        self.calls.append((function, args))
        if self.delay:
            await asyncio.sleep(self.delay)
        return function(*args)


def _worker(
    claimed: ClaimedTrainingRun | None,
    *,
    lease_repository: _LeaseRepository,
    trainer: _Trainer,
    heartbeat_seconds: float = 60,
    run_delay: float = 0,
):
    run = claimed.run if claimed is not None else _claim().run
    dataset_service = _DatasetService(run)
    lifecycle = _Lifecycle(run)
    artifact_service = _ArtifactService()
    run_sync = _RunSync(run_delay)
    material = SimpleNamespace(
        run=run,
        dataset=object(),
        input_dataset=object(),
        config=object(),
    )
    worker = TrainingWorker(
        _Database(),
        _settings(heartbeat_seconds=heartbeat_seconds),
        worker_id="worker-a",
        lease_repository_factory=lambda session: lease_repository,
        dataset_service_factory=lambda session: dataset_service,
        input_repository_factory=lambda session: _InputRepository(material),
        lifecycle_factory=lambda session: lifecycle,
        artifact_service_factory=lambda session: artifact_service,
        trainer_resolver=lambda family: trainer,
        run_sync=run_sync,
    )
    return worker, dataset_service, lifecycle, artifact_service, run_sync


async def test_no_claim_returns_without_starting_work() -> None:
    lease_repository = _LeaseRepository()
    worker, dataset, lifecycle, artifact, _ = _worker(
        None,
        lease_repository=lease_repository,
        trainer=_Trainer(),
    )

    assert await worker.run_once() is False
    assert dataset.calls == 0
    assert lifecycle.advances == []
    assert artifact.calls == []


async def test_worker_builds_fits_off_loop_advances_and_persists() -> None:
    claimed = _claim()
    lease_repository = _LeaseRepository(claimed)
    trainer = _Trainer()
    worker, dataset, lifecycle, artifact, run_sync = _worker(
        claimed,
        lease_repository=lease_repository,
        trainer=trainer,
        heartbeat_seconds=0.005,
        run_delay=0.03,
    )

    assert await worker.run_once() is True
    assert dataset.calls == 1
    assert run_sync.calls[0][0] == trainer.train
    assert lease_repository.heartbeats >= 1
    assert lifecycle.advances == ["evaluating", "persisting_artifact"]
    assert artifact.calls[0][1]["code_version"] == "test-code"
    assert artifact.calls[0][1]["lease"] == claimed.lease


async def test_recovery_from_evaluation_refits_without_rebuilding() -> None:
    claimed = _claim(stage="evaluating")
    lease_repository = _LeaseRepository(claimed)
    worker, dataset, lifecycle, artifact, _ = _worker(
        claimed,
        lease_repository=lease_repository,
        trainer=_Trainer(),
    )

    assert await worker.run_once() is True
    assert dataset.calls == 0
    assert lifecycle.advances == ["persisting_artifact"]
    assert len(artifact.calls) == 1


async def test_lease_loss_cancels_work_without_persisting_failure() -> None:
    claimed = _claim(stage="training")
    lease_repository = _LeaseRepository(
        claimed,
        heartbeat_error=LeaseLostError(str(claimed.run.id)),
    )
    worker, dataset, lifecycle, artifact, _ = _worker(
        claimed,
        lease_repository=lease_repository,
        trainer=_Trainer(),
        heartbeat_seconds=0,
        run_delay=0.03,
    )

    assert await worker.run_once() is True
    assert lifecycle.failures == []
    assert lease_repository.retries == []
    assert artifact.calls == []


async def test_contract_failure_is_terminal_and_transient_failure_retries() -> None:
    contract_claim = _claim(stage="training")
    contract_leases = _LeaseRepository(contract_claim)
    contract_worker, _, contract_lifecycle, _, _ = _worker(
        contract_claim,
        lease_repository=contract_leases,
        trainer=_Trainer(error=TrainingContractError("invalid dataset")),
    )
    await contract_worker.run_once()

    assert contract_lifecycle.failures[0]["code"] == "training_contract_error"
    assert contract_lifecycle.failures[0]["retryable"] is False
    assert contract_leases.retries == []

    retry_claim = _claim(stage="training")
    retry_leases = _LeaseRepository(retry_claim)
    retry_worker, _, retry_lifecycle, _, _ = _worker(
        retry_claim,
        lease_repository=retry_leases,
        trainer=_Trainer(error=OSError("temporary filesystem error")),
    )
    await retry_worker.run_once()

    assert retry_lifecycle.failures == []
    assert retry_leases.retries[0][1]["error"]["retryable"] is True
    assert retry_leases.retries[0][1]["error"]["code"] == ("training_infrastructure_error")


def test_unexpected_errors_do_not_enter_a_retry_storm() -> None:
    failure = classify_worker_failure(RuntimeError("implementation defect"))

    assert failure.code == "unexpected_training_error"
    assert failure.retryable is False
