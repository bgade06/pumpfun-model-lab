"""Versioned HTTP boundary for durable training-run lifecycle operations."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from pumpfun_intelligence.api.dependencies import get_training_run_service
from pumpfun_intelligence.auth.dependencies import WriterDependency
from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.domain import TrainingRunStatus
from pumpfun_intelligence.experiments.repository import IdempotencyConflictError
from pumpfun_intelligence.experiments.run_schemas import (
    TrainingRunCancelRequest,
    TrainingRunCreateRequest,
    TrainingRunDetail,
    TrainingRunEventResponse,
    TrainingRunListResponse,
    TrainingRunSummary,
)
from pumpfun_intelligence.experiments.service import (
    InvalidExperimentSpecError,
    InvalidTrainingRunTransitionError,
    TrainingRunNotFoundError,
    TrainingRunService,
)

router = APIRouter(prefix="/api/v1/training-runs", tags=["training-runs"])
TrainingRunServiceDependency = Annotated[
    TrainingRunService,
    Depends(get_training_run_service),
]


def _summary(run: TrainingRun) -> TrainingRunSummary:
    return TrainingRunSummary.model_validate(run)


def _detail(run: TrainingRun, events: list[TrainingRunEvent]) -> TrainingRunDetail:
    summary = _summary(run).model_dump()
    return TrainingRunDetail(
        **summary,
        normalized_spec=run.normalized_spec,
        dataset_summary=run.dataset_summary,
        error=run.error,
        completion_contract_version=run.completion_contract_version,
        attempt_count=run.attempt_count,
        events=[TrainingRunEventResponse.model_validate(event) for event in events],
    )


@router.post("", response_model=TrainingRunSummary, status_code=status.HTTP_202_ACCEPTED)
async def create_training_run(
    request: TrainingRunCreateRequest,
    response: Response,
    service: TrainingRunServiceDependency,
    principal: WriterDependency,
) -> TrainingRunSummary:
    try:
        result = await service.create(request, actor=principal.actor)
    except InvalidExperimentSpecError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "invalid_experiment_spec",
                "issues": [issue.model_dump() for issue in exc.issues],
            },
        ) from exc
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "idempotency_conflict",
                "message": "client_request_id already identifies a different specification",
            },
        ) from exc

    response.headers["Location"] = f"/api/v1/training-runs/{result.run.id}"
    response.headers["Idempotency-Replayed"] = str(result.replayed).lower()
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return _summary(result.run)


@router.get("", response_model=TrainingRunListResponse)
async def list_training_runs(
    service: TrainingRunServiceDependency,
    run_status: Annotated[
        TrainingRunStatus | None,
        Query(alias="status"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TrainingRunListResponse:
    runs, total = await service.list_runs(status=run_status, limit=limit, offset=offset)
    return TrainingRunListResponse(items=[_summary(run) for run in runs], total=total)


@router.get("/{run_id}", response_model=TrainingRunDetail)
async def get_training_run(
    run_id: UUID,
    service: TrainingRunServiceDependency,
) -> TrainingRunDetail:
    try:
        run, events = await service.detail(run_id)
    except TrainingRunNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "training_run_not_found"},
        ) from exc
    return _detail(run, events)


@router.post("/{run_id}/cancel", response_model=TrainingRunSummary)
async def cancel_training_run(
    run_id: UUID,
    request: TrainingRunCancelRequest,
    service: TrainingRunServiceDependency,
    principal: WriterDependency,
) -> TrainingRunSummary:
    try:
        run = await service.cancel(
            run_id,
            reason=request.reason,
            actor=principal.actor,
        )
    except TrainingRunNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "training_run_not_found"},
        ) from exc
    except InvalidTrainingRunTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "invalid_training_run_transition",
                "current_status": exc.current.value,
                "current_stage": exc.current_stage.value,
                "requested_status": exc.target.value,
                "requested_stage": exc.target_stage.value,
                "message": exc.reason,
            },
        ) from exc
    return _summary(run)
