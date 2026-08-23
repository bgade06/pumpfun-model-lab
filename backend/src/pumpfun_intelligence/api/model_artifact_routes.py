"""Versioned read API for finalized model artifacts and evaluation evidence."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pumpfun_intelligence.api.artifact_dependencies import (
    get_model_artifact_repository,
)
from pumpfun_intelligence.training.artifact_repository import (
    ModelArtifactRepository,
    PredictionReadRow,
)
from pumpfun_intelligence.training.artifact_schemas import (
    ArtifactEvaluationListResponse,
    ArtifactEvaluationResponse,
    ArtifactPartition,
    ModelArtifactDetail,
    ModelArtifactListResponse,
    ModelArtifactSummary,
    ModelPredictionListResponse,
    ModelPredictionResponse,
)

router = APIRouter(prefix="/api/v1", tags=["model-artifacts"])
ArtifactRepositoryDependency = Annotated[
    ModelArtifactRepository,
    Depends(get_model_artifact_repository),
]


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "model_artifact_not_found"},
    )


def _prediction_response(row: PredictionReadRow) -> ModelPredictionResponse:
    prediction = row.prediction
    dataset_row = row.dataset_row
    return ModelPredictionResponse(
        id=prediction.id,
        model_artifact_id=prediction.model_artifact_id,
        training_dataset_id=prediction.training_dataset_id,
        training_dataset_row_id=prediction.training_dataset_row_id,
        mint=dataset_row.mint,
        launch_observed_at=dataset_row.launch_observed_at,
        partition=prediction.partition,
        fixed_label=prediction.fixed_label,
        score=prediction.score,
        score_hex=prediction.score_hex,
        predicted_label=prediction.predicted_label,
        row_hash=prediction.row_hash,
        prediction_hash=prediction.prediction_hash,
        created_at=prediction.created_at,
    )


@router.get("/model-artifacts", response_model=ModelArtifactListResponse)
async def list_model_artifacts(
    repository: ArtifactRepositoryDependency,
    training_run_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ModelArtifactListResponse:
    artifacts, total = await repository.list_artifacts(
        training_run_id=training_run_id,
        limit=limit,
        offset=offset,
    )
    return ModelArtifactListResponse(
        items=[ModelArtifactSummary.model_validate(item) for item in artifacts],
        total=total,
    )


@router.get("/model-artifacts/{artifact_id}", response_model=ModelArtifactDetail)
async def get_model_artifact(
    artifact_id: UUID,
    repository: ArtifactRepositoryDependency,
) -> ModelArtifactDetail:
    artifact = await repository.get(artifact_id)
    if artifact is None:
        raise _not_found()
    return ModelArtifactDetail.model_validate(artifact)


@router.get(
    "/training-runs/{run_id}/model-artifact",
    response_model=ModelArtifactDetail,
)
async def get_training_run_artifact(
    run_id: UUID,
    repository: ArtifactRepositoryDependency,
) -> ModelArtifactDetail:
    artifact = await repository.get_by_run(run_id)
    if artifact is None:
        raise _not_found()
    return ModelArtifactDetail.model_validate(artifact)


@router.get(
    "/model-artifacts/{artifact_id}/evaluations",
    response_model=ArtifactEvaluationListResponse,
)
async def list_artifact_evaluations(
    artifact_id: UUID,
    repository: ArtifactRepositoryDependency,
) -> ArtifactEvaluationListResponse:
    if await repository.get(artifact_id) is None:
        raise _not_found()
    evaluations = await repository.list_evaluations(artifact_id)
    return ArtifactEvaluationListResponse(
        items=[ArtifactEvaluationResponse.model_validate(item) for item in evaluations],
        total=len(evaluations),
    )


@router.get(
    "/model-artifacts/{artifact_id}/predictions",
    response_model=ModelPredictionListResponse,
)
async def list_artifact_predictions(
    artifact_id: UUID,
    repository: ArtifactRepositoryDependency,
    partition: ArtifactPartition | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ModelPredictionListResponse:
    if await repository.get(artifact_id) is None:
        raise _not_found()
    rows, total = await repository.list_predictions(
        artifact_id,
        partition=partition,
        limit=limit,
        offset=offset,
    )
    return ModelPredictionListResponse(
        items=[_prediction_response(row) for row in rows],
        total=total,
    )
