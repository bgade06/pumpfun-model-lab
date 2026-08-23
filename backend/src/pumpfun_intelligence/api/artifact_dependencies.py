"""Request-scoped dependency for model-artifact reads."""

from collections.abc import AsyncIterator

from fastapi import Request

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.training.artifact_repository import ModelArtifactRepository


async def get_model_artifact_repository(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[ModelArtifactRepository]:
    async with request.app.state.database.sessions() as session:
        yield ModelArtifactRepository(session, workspace_id=principal.workspace_id)
