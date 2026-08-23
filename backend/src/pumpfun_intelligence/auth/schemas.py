"""Strict HTTP contracts for workspace identity and credentials."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AuthContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class PrincipalResponse(AuthContract):
    user_id: UUID
    workspace_id: UUID
    role: str
    api_key_id: UUID | None


class WorkspaceResponse(AuthContract):
    id: UUID
    slug: str
    name: str
    role: str
    created_at: datetime


class WorkspaceListResponse(AuthContract):
    items: list[WorkspaceResponse]


class WorkspaceCreateRequest(AuthContract):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
    name: str = Field(min_length=1, max_length=120)


class ApiKeyCreateRequest(AuthContract):
    name: str = Field(min_length=1, max_length=120)
    expires_at: datetime | None = None


class ApiKeyCreatedResponse(AuthContract):
    id: UUID
    name: str
    key_prefix: str
    api_key: str
    expires_at: datetime | None
    created_at: datetime


class AuditEventResponse(AuthContract):
    id: int
    workspace_id: UUID
    actor_user_id: UUID
    api_key_id: UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    details: dict[str, Any]
    created_at: datetime


class AuditEventListResponse(AuthContract):
    items: list[AuditEventResponse]
    total: int
