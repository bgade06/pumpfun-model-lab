"""Request-scoped dependency for read-only dashboard projections."""

from collections.abc import AsyncIterator

from fastapi import Request

from pumpfun_intelligence.analytics.service import DashboardAnalyticsService
from pumpfun_intelligence.auth.dependencies import PrincipalDependency


async def get_dashboard_analytics(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[DashboardAnalyticsService]:
    async with request.app.state.database.sessions() as session:
        yield DashboardAnalyticsService(session, workspace_id=principal.workspace_id)
