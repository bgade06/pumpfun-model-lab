"""Versioned API for paper deployment lifecycle and decision evidence."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from pumpfun_intelligence.api.paper_dependencies import get_paper_deployment_service
from pumpfun_intelligence.auth.dependencies import WriterDependency
from pumpfun_intelligence.paper.api_schemas import (
    PaperCandidateListResponse,
    PaperCandidateResponse,
    PaperDecisionListResponse,
    PaperDecisionResponse,
    PaperRunAccountResponse,
    PaperRunCommandRequest,
    PaperRunCreateRequest,
    PaperRunCreateResponse,
    PaperRunDetail,
    PaperRunEventListResponse,
    PaperRunEventResponse,
    PaperRunListResponse,
)
from pumpfun_intelligence.paper.deployment_service import (
    PaperDeploymentNotFoundError,
    PaperDeploymentService,
    PaperDeploymentStateError,
)
from pumpfun_intelligence.paper.ledger_service import (
    PaperLedgerIdempotencyConflictError,
    PaperLedgerPersistenceError,
    PaperRunNotFoundError,
)

router = APIRouter(prefix="/api/v1/paper-runs", tags=["paper-runs"])
PaperServiceDependency = Annotated[
    PaperDeploymentService,
    Depends(get_paper_deployment_service),
]


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "paper_run_not_found"},
    )


@router.post("", response_model=PaperRunCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_paper_run(
    request: PaperRunCreateRequest,
    response: Response,
    service: PaperServiceDependency,
    principal: WriterDependency,
) -> PaperRunCreateResponse:
    try:
        result = await service.create(request, actor=principal.actor)
    except PaperRunNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "strategy_version_not_found"},
        ) from exc
    except PaperLedgerIdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "idempotency_conflict"},
        ) from exc
    except PaperLedgerPersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_paper_run", "message": str(exc)},
        ) from exc
    response.headers["Location"] = f"/api/v1/paper-runs/{result.run.id}"
    response.headers["Idempotency-Replayed"] = str(result.replayed).lower()
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return PaperRunCreateResponse(
        run=PaperRunDetail.model_validate(result.run),
        account=PaperRunAccountResponse.model_validate(result.account),
    )


@router.get("", response_model=PaperRunListResponse)
async def list_paper_runs(
    service: PaperServiceDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaperRunListResponse:
    runs, total = await service.list_runs(limit=limit, offset=offset)
    return PaperRunListResponse(
        items=[PaperRunDetail.model_validate(run) for run in runs],
        total=total,
    )


@router.get("/{paper_run_id}", response_model=PaperRunDetail)
async def get_paper_run(
    paper_run_id: UUID,
    service: PaperServiceDependency,
) -> PaperRunDetail:
    try:
        run = await service.get(paper_run_id)
    except PaperDeploymentNotFoundError as exc:
        raise _not_found() from exc
    return PaperRunDetail.model_validate(run)


async def _command(
    service: PaperDeploymentService,
    paper_run_id: UUID,
    command: str,
    request: PaperRunCommandRequest | None,
    actor: str,
) -> PaperRunDetail:
    try:
        run = await getattr(service, command)(
            paper_run_id,
            actor=actor,
            message=request.message if request else None,
        )
    except PaperDeploymentNotFoundError as exc:
        raise _not_found() from exc
    except PaperDeploymentStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "invalid_paper_run_transition", "message": str(exc)},
        ) from exc
    return PaperRunDetail.model_validate(run)


@router.post("/{paper_run_id}/activate", response_model=PaperRunDetail)
async def activate_paper_run(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    principal: WriterDependency,
    request: PaperRunCommandRequest | None = None,
) -> PaperRunDetail:
    return await _command(service, paper_run_id, "activate", request, principal.actor)


@router.post("/{paper_run_id}/pause", response_model=PaperRunDetail)
async def pause_paper_run(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    principal: WriterDependency,
    request: PaperRunCommandRequest | None = None,
) -> PaperRunDetail:
    return await _command(service, paper_run_id, "pause", request, principal.actor)


@router.post("/{paper_run_id}/resume", response_model=PaperRunDetail)
async def resume_paper_run(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    principal: WriterDependency,
    request: PaperRunCommandRequest | None = None,
) -> PaperRunDetail:
    return await _command(service, paper_run_id, "resume", request, principal.actor)


@router.post("/{paper_run_id}/stop", response_model=PaperRunDetail)
async def stop_paper_run(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    principal: WriterDependency,
    request: PaperRunCommandRequest | None = None,
) -> PaperRunDetail:
    return await _command(service, paper_run_id, "stop", request, principal.actor)


@router.get("/{paper_run_id}/events", response_model=PaperRunEventListResponse)
async def list_paper_run_events(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaperRunEventListResponse:
    try:
        items, total = await service.list_events(paper_run_id, limit=limit, offset=offset)
    except PaperDeploymentNotFoundError as exc:
        raise _not_found() from exc
    return PaperRunEventListResponse(
        items=[PaperRunEventResponse.model_validate(item) for item in items],
        total=total,
    )


@router.get("/{paper_run_id}/candidates", response_model=PaperCandidateListResponse)
async def list_paper_candidates(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaperCandidateListResponse:
    try:
        items, total = await service.list_candidates(paper_run_id, limit=limit, offset=offset)
    except PaperDeploymentNotFoundError as exc:
        raise _not_found() from exc
    return PaperCandidateListResponse(
        items=[PaperCandidateResponse.model_validate(item) for item in items],
        total=total,
    )


@router.get("/{paper_run_id}/decisions", response_model=PaperDecisionListResponse)
async def list_paper_decisions(
    paper_run_id: UUID,
    service: PaperServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaperDecisionListResponse:
    try:
        items, total = await service.list_decisions(paper_run_id, limit=limit, offset=offset)
    except PaperDeploymentNotFoundError as exc:
        raise _not_found() from exc
    return PaperDecisionListResponse(
        items=[PaperDecisionResponse.model_validate(item) for item in items],
        total=total,
    )
