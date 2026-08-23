from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pumpfun_intelligence.db.models import TrainingRun
from pumpfun_intelligence.experiments.dataset_repository import DatasetPersistResult
from pumpfun_intelligence.experiments.dataset_service import (
    DatasetBuildService,
    DatasetBuildStateError,
)
from pumpfun_intelligence.experiments.domain import TrainingRunStage, TrainingRunStatus
from pumpfun_intelligence.experiments.lease import TrainingRunLease


def _run(*, status: str = "running", stage: str = "preparing_dataset") -> TrainingRun:
    return TrainingRun(
        id=uuid4(),
        status=status,
        stage=stage,
        progress=Decimal("0"),
        normalized_spec={"evaluation": {"validation_fraction": 0.2}},
        dataset_summary=None,
        worker_id="worker:test",
        attempt_count=1,
    )


def _dataset(run: TrainingRun, *, positives: int = 5, negatives: int = 5):
    return SimpleNamespace(
        id=uuid4(),
        training_run_id=run.id,
        fingerprint="a" * 64,
        candidate_count=10,
        included_count=positives + negatives,
        excluded_count=10 - positives - negatives,
        positive_count=positives,
        negative_count=negatives,
        train_count=6,
        validation_count=2,
        test_count=2,
        partition_summary={
            "train": {
                "rows": 6,
                "positives": 6 if negatives == 0 else 3,
                "negatives": 0 if negatives == 0 else 3,
            }
        },
        exclusion_summary={},
    )


class _RunRepository:
    def __init__(self, run: TrainingRun) -> None:
        self.run = run

    async def get(self, run_id, *, for_update: bool = False):
        return self.run if run_id == self.run.id else None


class _DatasetRepository:
    session = None

    def __init__(self, dataset=None, *, existing: bool = False) -> None:
        self.dataset = dataset
        self.existing = existing

    async def get_by_run(self, run_id):
        if self.existing and self.dataset and self.dataset.training_run_id == run_id:
            return self.dataset
        return None

    async def persist(self, prepared, training_run_id):
        self.existing = True
        return DatasetPersistResult(dataset=self.dataset, replayed=False)


class _Builder:
    async def prepare(self, run):
        return object()


class _Lifecycle:
    def __init__(self, run: TrainingRun) -> None:
        self.run = run
        self.calls = []

    async def advance(
        self, run_id, *, stage, progress, actor, message, lease, dataset_summary=None
    ):
        self.run.status = TrainingRunStatus.RUNNING.value
        self.run.stage = stage.value
        self.run.progress = Decimal(str(progress))
        if dataset_summary is not None:
            self.run.dataset_summary = dataset_summary
        self.calls.append(("advance", stage.value))
        return self.run

    async def fail(self, run_id, *, error, actor, message, lease):
        self.run.status = TrainingRunStatus.FAILED.value
        self.run.stage = TrainingRunStage.FAILED.value
        self.run.error = error
        self.calls.append(("fail", error["code"]))
        return self.run


async def test_build_advances_a_viable_dataset_to_training() -> None:
    run = _run()
    dataset = _dataset(run)
    lifecycle = _Lifecycle(run)
    service = DatasetBuildService(
        _RunRepository(run),  # type: ignore[arg-type]
        _DatasetRepository(dataset),  # type: ignore[arg-type]
        builder=_Builder(),  # type: ignore[arg-type]
        lifecycle=lifecycle,  # type: ignore[arg-type]
    )

    lease = TrainingRunLease(run.id, "worker:test", 1)
    result = await service.build(run.id, lease=lease)

    assert result.dataset is dataset
    assert run.stage == TrainingRunStage.TRAINING.value
    assert run.dataset_summary["dataset_fingerprint"] == "a" * 64
    assert lifecycle.calls == [("advance", "training")]


async def test_build_persists_summary_before_failing_an_untrainable_dataset() -> None:
    run = _run()
    dataset = _dataset(run, positives=10, negatives=0)
    lifecycle = _Lifecycle(run)
    service = DatasetBuildService(
        _RunRepository(run),  # type: ignore[arg-type]
        _DatasetRepository(dataset),  # type: ignore[arg-type]
        builder=_Builder(),  # type: ignore[arg-type]
        lifecycle=lifecycle,  # type: ignore[arg-type]
    )

    lease = TrainingRunLease(run.id, "worker:test", 1)
    await service.build(run.id, lease=lease)

    assert run.status == TrainingRunStatus.FAILED.value
    assert run.error == {
        "code": "single_class_training_partition",
        "positive_count": 6,
        "negative_count": 0,
    }
    assert run.dataset_summary["dataset_id"] == str(dataset.id)
    assert lifecycle.calls[-1] == ("fail", "single_class_training_partition")


async def test_build_rejects_a_run_that_skipped_dataset_preparation() -> None:
    run = _run(status="running", stage="training")
    service = DatasetBuildService(
        _RunRepository(run),  # type: ignore[arg-type]
        _DatasetRepository(),  # type: ignore[arg-type]
        builder=_Builder(),  # type: ignore[arg-type]
        lifecycle=_Lifecycle(run),  # type: ignore[arg-type]
    )

    with pytest.raises(DatasetBuildStateError):
        await service.build(
            run.id,
            lease=TrainingRunLease(run.id, "worker:test", 1),
        )
