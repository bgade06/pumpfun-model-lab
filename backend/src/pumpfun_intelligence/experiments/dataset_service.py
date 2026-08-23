"""Worker-facing orchestration for one immutable dataset build."""

from typing import Any
from uuid import UUID

from pumpfun_intelligence.db.models import TrainingDataset
from pumpfun_intelligence.experiments.dataset import DatasetBuilder
from pumpfun_intelligence.experiments.dataset_repository import (
    DatasetPersistResult,
    TrainingDatasetRepository,
)
from pumpfun_intelligence.experiments.domain import (
    TrainingRunStage,
    TrainingRunStatus,
)
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.service import (
    TrainingRunNotFoundError,
    TrainingRunService,
)


class DatasetBuildStateError(RuntimeError):
    """The run is outside the lifecycle stage that may construct a dataset."""


class DatasetBuildService:
    def __init__(
        self,
        run_repository: TrainingRunRepository,
        dataset_repository: TrainingDatasetRepository,
        *,
        builder: DatasetBuilder | None = None,
        lifecycle: TrainingRunService | None = None,
    ) -> None:
        self.run_repository = run_repository
        self.dataset_repository = dataset_repository
        self.builder = builder or DatasetBuilder(dataset_repository.session)
        self.lifecycle = lifecycle or TrainingRunService(run_repository)

    async def build(
        self,
        run_id: UUID,
        *,
        lease: TrainingRunLease,
        actor: str = "worker:dataset",
    ) -> DatasetPersistResult:
        """Materialize once and hand a viable run to the Step 4 training stage."""

        run = await self.run_repository.get(run_id)
        if run is None:
            raise TrainingRunNotFoundError(str(run_id))

        existing = await self.dataset_repository.get_by_run(run_id)
        if existing is not None:
            await self._reconcile_run(existing, actor=actor, lease=lease)
            return DatasetPersistResult(dataset=existing, replayed=True)

        if (
            run.status != TrainingRunStatus.RUNNING.value
            or run.stage != TrainingRunStage.PREPARING_DATASET.value
        ):
            raise DatasetBuildStateError(f"cannot build dataset from {run.status}/{run.stage}")

        prepared = await self.builder.prepare(run)
        result = await self.dataset_repository.persist(prepared, run_id)
        await self._reconcile_run(result.dataset, actor=actor, lease=lease)
        return result

    async def _reconcile_run(
        self,
        dataset: TrainingDataset,
        *,
        actor: str,
        lease: TrainingRunLease,
    ) -> None:
        run = await self.run_repository.get(dataset.training_run_id)
        if run is None:
            raise TrainingRunNotFoundError(str(dataset.training_run_id))
        if run.status in {
            TrainingRunStatus.FAILED.value,
            TrainingRunStatus.CANCELLED.value,
            TrainingRunStatus.SUCCEEDED.value,
        }:
            return
        if run.stage != TrainingRunStage.PREPARING_DATASET.value:
            return

        summary = _dataset_summary(dataset)
        quality_error = _quality_error(dataset, run.normalized_spec)
        if quality_error is not None:
            await self.lifecycle.advance(
                run.id,
                stage=TrainingRunStage.PREPARING_DATASET,
                progress=0.2,
                actor=actor,
                message="Dataset finalized with an unusable sample",
                dataset_summary=summary,
                lease=lease,
            )
            await self.lifecycle.fail(
                run.id,
                error=quality_error,
                actor=actor,
                message="Dataset cannot support model fitting",
                lease=lease,
            )
            return
        await self.lifecycle.advance(
            run.id,
            stage=TrainingRunStage.TRAINING,
            progress=0.25,
            actor=actor,
            message="Dataset finalized",
            dataset_summary=summary,
            lease=lease,
        )


def _dataset_summary(dataset: TrainingDataset) -> dict[str, Any]:
    return {
        "dataset_id": str(dataset.id),
        "dataset_fingerprint": dataset.fingerprint,
        "candidate_count": dataset.candidate_count,
        "included_count": dataset.included_count,
        "excluded_count": dataset.excluded_count,
        "positive_count": dataset.positive_count,
        "negative_count": dataset.negative_count,
        "partitions": dataset.partition_summary,
        "exclusions": dataset.exclusion_summary,
    }


def _quality_error(
    dataset: TrainingDataset,
    normalized_spec: dict[str, Any],
) -> dict[str, Any] | None:
    if dataset.candidate_count == 0:
        return {"code": "no_dataset_candidates"}
    if dataset.included_count == 0:
        return {"code": "no_eligible_dataset_rows"}
    required = {"train": dataset.train_count, "test": dataset.test_count}
    if normalized_spec["evaluation"]["validation_fraction"] > 0:
        required["validation"] = dataset.validation_count
    empty = sorted(name for name, count in required.items() if count == 0)
    if empty:
        return {"code": "empty_dataset_partition", "partitions": empty}
    train = dataset.partition_summary["train"]
    if train["positives"] == 0 or train["negatives"] == 0:
        return {
            "code": "single_class_training_partition",
            "positive_count": train["positives"],
            "negative_count": train["negatives"],
        }
    return None
