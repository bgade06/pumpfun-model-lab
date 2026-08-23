"""Read-only API that keeps historical and forward evidence explicitly distinct."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pumpfun_intelligence.analytics.schemas import (
    ArtifactDiagnosticsResponse,
    PaperDecisionDrilldownResponse,
    PaperOutcomesResponse,
    PaperRunComparisonResponse,
)
from pumpfun_intelligence.analytics.service import (
    AnalyticsNotFoundError,
    DashboardAnalyticsService,
)
from pumpfun_intelligence.api.analytics_dependencies import get_dashboard_analytics

router = APIRouter(prefix="/api/v1", tags=["dashboard-analytics"])
AnalyticsDependency = Annotated[
    DashboardAnalyticsService,
    Depends(get_dashboard_analytics),
]


def _not_found(kind: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": f"{kind}_not_found"},
    )


@router.get(
    "/model-artifacts/{artifact_id}/diagnostics",
    response_model=ArtifactDiagnosticsResponse,
)
async def artifact_diagnostics(
    artifact_id: UUID,
    service: AnalyticsDependency,
) -> ArtifactDiagnosticsResponse:
    try:
        return await service.artifact_diagnostics(artifact_id)
    except AnalyticsNotFoundError as exc:
        raise _not_found("model_artifact") from exc


@router.get(
    "/paper-runs/{paper_run_id}/outcomes",
    response_model=PaperOutcomesResponse,
)
async def paper_outcomes(
    paper_run_id: UUID,
    service: AnalyticsDependency,
) -> PaperOutcomesResponse:
    try:
        return await service.paper_outcomes(paper_run_id)
    except AnalyticsNotFoundError as exc:
        raise _not_found("paper_run") from exc


@router.get(
    "/paper-runs/{paper_run_id}/decisions/{decision_id}",
    response_model=PaperDecisionDrilldownResponse,
)
async def decision_drilldown(
    paper_run_id: UUID,
    decision_id: UUID,
    service: AnalyticsDependency,
) -> PaperDecisionDrilldownResponse:
    try:
        return await service.decision_drilldown(paper_run_id, decision_id)
    except AnalyticsNotFoundError as exc:
        raise _not_found("paper_decision") from exc


@router.get("/paper-run-comparisons", response_model=PaperRunComparisonResponse)
async def compare_paper_runs(
    service: AnalyticsDependency,
    paper_run_id: Annotated[list[UUID], Query(min_length=2, max_length=5)],
) -> PaperRunComparisonResponse:
    try:
        return await service.compare_paper_runs(paper_run_id)
    except AnalyticsNotFoundError as exc:
        raise _not_found("paper_run") from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_paper_run_comparison", "message": str(exc)},
        ) from exc
