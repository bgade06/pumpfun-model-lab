"""Workspace identity, credential rotation, and actor-audit API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pumpfun_intelligence.auth.dependencies import PrincipalDependency, WriterDependency
from pumpfun_intelligence.auth.schemas import (
    ApiKeyCreatedResponse,
    ApiKeyCreateRequest,
    AuditEventListResponse,
    AuditEventResponse,
    PrincipalResponse,
    WorkspaceCreateRequest,
    WorkspaceListResponse,
    WorkspaceResponse,
)
from pumpfun_intelligence.auth.service import (
    AuthenticationError,
    WorkspaceConflictError,
    WorkspaceService,
)

router = APIRouter(prefix="/api/v1", tags=["workspaces"])


async def _service(request: Request):
    async with request.app.state.database.sessions() as session:
        yield WorkspaceService(session)


WorkspaceServiceDependency = Annotated[WorkspaceService, Depends(_service)]


@router.get("/me", response_model=PrincipalResponse)
async def current_principal(principal: PrincipalDependency) -> PrincipalResponse:
    return PrincipalResponse(
        user_id=principal.user_id,
        workspace_id=principal.workspace_id,
        role=principal.role,
        api_key_id=principal.api_key_id,
    )


@router.get("/workspaces", response_model=WorkspaceListResponse)
async def list_workspaces(
    principal: PrincipalDependency,
    service: WorkspaceServiceDependency,
) -> WorkspaceListResponse:
    rows = await service.list_for_user(principal.user_id)
    return WorkspaceListResponse(
        items=[
            WorkspaceResponse(
                id=workspace.id,
                slug=workspace.slug,
                name=workspace.name,
                role=role,
                created_at=workspace.created_at,
            )
            for workspace, role in rows
        ]
    )


@router.post(
    "/workspaces",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace(
    request: WorkspaceCreateRequest,
    principal: WriterDependency,
    service: WorkspaceServiceDependency,
) -> WorkspaceResponse:
    try:
        workspace = await service.create_workspace(
            principal=principal,
            slug=request.slug,
            name=request.name,
        )
    except WorkspaceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "workspace_slug_conflict"},
        ) from exc
    return WorkspaceResponse(
        id=workspace.id,
        slug=workspace.slug,
        name=workspace.name,
        role="owner",
        created_at=workspace.created_at,
    )


@router.post(
    "/api-keys",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    request: ApiKeyCreateRequest,
    principal: WriterDependency,
    service: WorkspaceServiceDependency,
) -> ApiKeyCreatedResponse:
    try:
        row, plaintext = await service.create_api_key(
            principal=principal,
            name=request.name,
            expires_at=request.expires_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_api_key_expiry", "message": str(exc)},
        ) from exc
    return ApiKeyCreatedResponse(
        id=row.id,
        name=row.name,
        key_prefix=row.key_prefix,
        api_key=plaintext,
        expires_at=row.expires_at,
        created_at=row.created_at,
    )


@router.post("/api-keys/{api_key_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    api_key_id: UUID,
    principal: WriterDependency,
    service: WorkspaceServiceDependency,
) -> None:
    try:
        await service.revoke_api_key(principal=principal, api_key_id=api_key_id)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "api_key_not_found"},
        ) from exc


@router.get("/audit-events", response_model=AuditEventListResponse)
async def list_audit_events(
    principal: PrincipalDependency,
    service: WorkspaceServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditEventListResponse:
    items, total = await service.list_audit(
        principal=principal,
        limit=limit,
        offset=offset,
    )
    return AuditEventListResponse(
        items=[AuditEventResponse.model_validate(item) for item in items],
        total=total,
    )
