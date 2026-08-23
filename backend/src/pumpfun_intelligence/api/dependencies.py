"""Request-scoped application-service dependencies for the HTTP layer."""

from collections.abc import AsyncIterator

from fastapi import Request

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.experiments.dataset_repository import (
    TrainingDatasetRepository,
)
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.service import TrainingRunService


async def get_training_dataset_repository(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[TrainingDatasetRepository]:
    async with request.app.state.database.sessions() as session:
        yield TrainingDatasetRepository(session, workspace_id=principal.workspace_id)


async def get_training_run_service(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[TrainingRunService]:
    async with request.app.state.database.sessions() as session:
        yield TrainingRunService(
            TrainingRunRepository(session, workspace_id=principal.workspace_id)
        )
