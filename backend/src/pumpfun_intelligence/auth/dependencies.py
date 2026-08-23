"""FastAPI authentication and role dependencies."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status

from pumpfun_intelligence.auth.service import (
    AuthenticationError,
    AuthenticationService,
    AuthorizationError,
    Principal,
)
from pumpfun_intelligence.config import get_settings


async def get_principal(
    request: Request,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    x_workspace_id: Annotated[UUID | None, Header(alias="X-Workspace-ID")] = None,
) -> Principal:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    try:
        async with request.app.state.database.sessions() as session:
            return await AuthenticationService(session).authenticate(
                api_key=x_api_key,
                requested_workspace_id=x_workspace_id,
                auth_required=settings.auth_required,
            )
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "authentication_failed", "message": str(exc)},
            headers={"WWW-Authenticate": "ApiKey"},
        ) from exc
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "workspace_access_denied", "message": str(exc)},
        ) from exc


async def require_writer(
    principal: Annotated[Principal, Depends(get_principal)],
) -> Principal:
    if not principal.can_write:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "workspace_write_denied"},
        )
    return principal


PrincipalDependency = Annotated[Principal, Depends(get_principal)]
WriterDependency = Annotated[Principal, Depends(require_writer)]
