"""Request-scoped dependency for paper deployment control and reads."""

from collections.abc import AsyncIterator

from fastapi import Request

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.paper.deployment_service import PaperDeploymentService


async def get_paper_deployment_service(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[PaperDeploymentService]:
    async with request.app.state.database.sessions() as session:
        yield PaperDeploymentService(session, workspace_id=principal.workspace_id)
