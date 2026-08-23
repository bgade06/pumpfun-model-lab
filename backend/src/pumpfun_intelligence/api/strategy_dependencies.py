"""Request-scoped dependency for immutable strategy authoring."""

from collections.abc import AsyncIterator

from fastapi import Request

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.paper.repository import StrategyRepository
from pumpfun_intelligence.paper.service import StrategyService


async def get_strategy_service(
    request: Request,
    principal: PrincipalDependency,
) -> AsyncIterator[StrategyService]:
    async with request.app.state.database.sessions() as session:
        yield StrategyService(StrategyRepository(session, workspace_id=principal.workspace_id))
