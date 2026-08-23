"""Versioned HTTP boundary for strategy capabilities and immutable authoring."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from pumpfun_intelligence.api.strategy_dependencies import get_strategy_service
from pumpfun_intelligence.auth.dependencies import WriterDependency
from pumpfun_intelligence.paper.api_schemas import (
    StrategyCreateRequest,
    StrategyCreateResponse,
    StrategyListResponse,
    StrategySummary,
    StrategyVersionCreateRequest,
    StrategyVersionDetail,
    StrategyVersionListResponse,
)
from pumpfun_intelligence.paper.contracts import (
    PaperStrategyCapabilitiesResponse,
    PaperStrategySpec,
    StrategyValidationResponse,
)
from pumpfun_intelligence.paper.service import (
    InvalidStrategySpecError,
    ModelArtifactNotFoundError,
    StrategyIdempotencyConflictError,
    StrategyNotFoundError,
    StrategyService,
)
from pumpfun_intelligence.paper.strategy import (
    PAPER_STRATEGY_CAPABILITIES,
    validate_strategy_spec,
)

router = APIRouter(prefix="/api/v1", tags=["strategies"])
StrategyServiceDependency = Annotated[
    StrategyService,
    Depends(get_strategy_service),
]


def _not_found(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": code})


def _invalid(exc: InvalidStrategySpecError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "code": "invalid_strategy_spec",
            "issues": [issue.model_dump() for issue in exc.issues],
        },
    )


@router.get(
    "/strategy-capabilities",
    response_model=PaperStrategyCapabilitiesResponse,
)
async def strategy_capabilities() -> PaperStrategyCapabilitiesResponse:
    return PAPER_STRATEGY_CAPABILITIES


@router.post(
    "/strategy-specs/validate",
    response_model=StrategyValidationResponse,
)
async def validate_strategy(spec: PaperStrategySpec) -> StrategyValidationResponse:
    return validate_strategy_spec(spec)


@router.post(
    "/strategies",
    response_model=StrategyCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_strategy(
    request: StrategyCreateRequest,
    response: Response,
    service: StrategyServiceDependency,
    _principal: WriterDependency,
) -> StrategyCreateResponse:
    try:
        result = await service.create(request)
    except ModelArtifactNotFoundError as exc:
        raise _not_found("model_artifact_not_found") from exc
    except InvalidStrategySpecError as exc:
        raise _invalid(exc) from exc
    except StrategyIdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "idempotency_conflict"},
        ) from exc

    response.headers["Location"] = f"/api/v1/strategies/{result.strategy.id}"
    response.headers["Idempotency-Replayed"] = str(result.replayed).lower()
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return StrategyCreateResponse(
        strategy=StrategySummary.model_validate(result.strategy),
        version=StrategyVersionDetail.model_validate(result.version),
    )


@router.get("/strategies", response_model=StrategyListResponse)
async def list_strategies(
    service: StrategyServiceDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StrategyListResponse:
    strategies, total = await service.list_strategies(limit=limit, offset=offset)
    return StrategyListResponse(
        items=[StrategySummary.model_validate(item) for item in strategies],
        total=total,
    )


@router.get("/strategies/{strategy_id}", response_model=StrategySummary)
async def get_strategy(
    strategy_id: UUID,
    service: StrategyServiceDependency,
) -> StrategySummary:
    try:
        strategy = await service.get_strategy(strategy_id)
    except StrategyNotFoundError as exc:
        raise _not_found("strategy_not_found") from exc
    return StrategySummary.model_validate(strategy)


@router.post(
    "/strategies/{strategy_id}/versions",
    response_model=StrategyVersionDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_strategy_version(
    strategy_id: UUID,
    request: StrategyVersionCreateRequest,
    response: Response,
    service: StrategyServiceDependency,
    _principal: WriterDependency,
) -> StrategyVersionDetail:
    try:
        result = await service.create_version(strategy_id, request)
    except StrategyNotFoundError as exc:
        raise _not_found("strategy_not_found") from exc
    except ModelArtifactNotFoundError as exc:
        raise _not_found("model_artifact_not_found") from exc
    except InvalidStrategySpecError as exc:
        raise _invalid(exc) from exc
    except StrategyIdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "idempotency_conflict"},
        ) from exc

    response.headers["Location"] = f"/api/v1/strategy-versions/{result.version.id}"
    response.headers["Idempotency-Replayed"] = str(result.replayed).lower()
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return StrategyVersionDetail.model_validate(result.version)


@router.get(
    "/strategies/{strategy_id}/versions",
    response_model=StrategyVersionListResponse,
)
async def list_strategy_versions(
    strategy_id: UUID,
    service: StrategyServiceDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StrategyVersionListResponse:
    try:
        versions, total = await service.list_versions(
            strategy_id,
            limit=limit,
            offset=offset,
        )
    except StrategyNotFoundError as exc:
        raise _not_found("strategy_not_found") from exc
    return StrategyVersionListResponse(
        items=[StrategyVersionDetail.model_validate(item) for item in versions],
        total=total,
    )


@router.get(
    "/strategy-versions/{version_id}",
    response_model=StrategyVersionDetail,
)
async def get_strategy_version(
    version_id: UUID,
    service: StrategyServiceDependency,
) -> StrategyVersionDetail:
    try:
        version = await service.get_version(version_id)
    except StrategyNotFoundError as exc:
        raise _not_found("strategy_version_not_found") from exc
    return StrategyVersionDetail.model_validate(version)
