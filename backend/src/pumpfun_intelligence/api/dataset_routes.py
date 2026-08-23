"""Read-only HTTP boundary for completed dataset snapshots."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from pumpfun_intelligence.api.dependencies import get_training_dataset_repository
from pumpfun_intelligence.experiments.dataset_repository import (
    TrainingDatasetRepository,
)
from pumpfun_intelligence.experiments.dataset_schemas import TrainingDatasetResponse

router = APIRouter(prefix="/api/v1/training-runs", tags=["training-datasets"])
DatasetRepositoryDependency = Annotated[
    TrainingDatasetRepository,
    Depends(get_training_dataset_repository),
]


@router.get("/{run_id}/dataset", response_model=TrainingDatasetResponse)
async def get_training_dataset(
    run_id: UUID,
    repository: DatasetRepositoryDependency,
) -> TrainingDatasetResponse:
    dataset = await repository.get_by_run(run_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "training_dataset_not_found"},
        )
    return TrainingDatasetResponse.model_validate(dataset)
