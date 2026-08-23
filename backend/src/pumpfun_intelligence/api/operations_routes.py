"""Authenticated operational status and idempotency-audit boundary."""

from datetime import timedelta

from fastapi import APIRouter, Request

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.operations.schemas import OperationsStatusResponse
from pumpfun_intelligence.operations.service import OperationsService

router = APIRouter(prefix="/api/v1/operations", tags=["operations"])


@router.get("/status", response_model=OperationsStatusResponse)
async def operations_status(
    request: Request,
    _principal: PrincipalDependency,
) -> OperationsStatusResponse:
    async with request.app.state.database.sessions() as session:
        return await OperationsService(session).status(stale_after=timedelta(seconds=60))
