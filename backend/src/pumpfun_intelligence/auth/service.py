"""API-key authentication, workspace selection, and append-only actor audit."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_USER_ID, DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    ApiKey,
    AuditEvent,
    User,
    Workspace,
    WorkspaceMembership,
)

WRITER_ROLES = {"owner", "admin", "member"}


class AuthenticationError(PermissionError):
    pass


class AuthorizationError(PermissionError):
    pass


class WorkspaceConflictError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    workspace_id: UUID
    role: str
    api_key_id: UUID | None

    @property
    def actor(self) -> str:
        return f"user:{self.user_id}"

    @property
    def can_write(self) -> bool:
        return self.role in WRITER_ROLES


def api_key_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return f"pfmvp_{secrets.token_urlsafe(32)}"


class AuthenticationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def authenticate(
        self,
        *,
        api_key: str | None,
        requested_workspace_id: UUID | None,
        auth_required: bool,
    ) -> Principal:
        if not api_key:
            if auth_required:
                raise AuthenticationError("an X-API-Key header is required")
            if requested_workspace_id not in {None, DEFAULT_WORKSPACE_ID}:
                raise AuthorizationError(
                    "the local development principal is limited to the seeded workspace"
                )
            return Principal(
                user_id=DEFAULT_USER_ID,
                workspace_id=DEFAULT_WORKSPACE_ID,
                role="owner",
                api_key_id=None,
            )
        now = datetime.now(timezone.utc)
        row = (
            await self.session.execute(
                select(ApiKey, User)
                .join(User, User.id == ApiKey.user_id)
                .where(
                    ApiKey.key_hash == api_key_digest(api_key),
                    ApiKey.revoked_at.is_(None),
                    User.is_active.is_(True),
                )
            )
        ).one_or_none()
        if row is None or (row[0].expires_at is not None and row[0].expires_at <= now):
            raise AuthenticationError("the API key is invalid, expired, or revoked")
        key, user = row
        key.last_used_at = now
        await self.session.commit()
        memberships = list(
            (
                await self.session.scalars(
                    select(WorkspaceMembership).where(WorkspaceMembership.user_id == user.id)
                )
            ).all()
        )
        if requested_workspace_id is not None:
            membership = next(
                (item for item in memberships if item.workspace_id == requested_workspace_id),
                None,
            )
            if membership is None:
                raise AuthorizationError("the user is not a member of this workspace")
        elif len(memberships) == 1:
            membership = memberships[0]
        elif not memberships:
            raise AuthorizationError("the user has no workspace membership")
        else:
            raise AuthorizationError("X-Workspace-ID is required for multi-workspace users")
        return Principal(
            user_id=user.id,
            workspace_id=membership.workspace_id,
            role=membership.role,
            api_key_id=key.id,
        )


class WorkspaceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_user(self, user_id: UUID) -> list[tuple[Workspace, str]]:
        rows = (
            await self.session.execute(
                select(Workspace, WorkspaceMembership.role)
                .join(
                    WorkspaceMembership,
                    WorkspaceMembership.workspace_id == Workspace.id,
                )
                .where(WorkspaceMembership.user_id == user_id)
                .order_by(Workspace.name, Workspace.id)
            )
        ).all()
        return [(row[0], row[1]) for row in rows]

    async def create_workspace(
        self,
        *,
        principal: Principal,
        slug: str,
        name: str,
    ) -> Workspace:
        workspace = Workspace(id=uuid4(), slug=slug, name=" ".join(name.split()))
        self.session.add(workspace)
        await self.session.flush()
        self.session.add(
            WorkspaceMembership(
                workspace_id=workspace.id,
                user_id=principal.user_id,
                role="owner",
            )
        )
        self._audit(
            principal,
            workspace_id=workspace.id,
            action="workspace.created",
            resource_type="workspace",
            resource_id=str(workspace.id),
            details={"slug": slug},
        )
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise WorkspaceConflictError(slug) from exc
        await self.session.refresh(workspace)
        return workspace

    async def create_api_key(
        self,
        *,
        principal: Principal,
        name: str,
        expires_at: datetime | None,
    ) -> tuple[ApiKey, str]:
        if expires_at is not None:
            if expires_at.tzinfo is None or expires_at <= datetime.now(timezone.utc):
                raise ValueError("API key expiry must be a future timezone-aware timestamp")
        plaintext = generate_api_key()
        row = ApiKey(
            id=uuid4(),
            user_id=principal.user_id,
            name=" ".join(name.split()),
            key_prefix=plaintext[:16],
            key_hash=api_key_digest(plaintext),
            expires_at=expires_at,
        )
        self.session.add(row)
        self._audit(
            principal,
            workspace_id=principal.workspace_id,
            action="api_key.created",
            resource_type="api_key",
            resource_id=str(row.id),
            details={
                "name": row.name,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        await self.session.commit()
        await self.session.refresh(row)
        return row, plaintext

    async def revoke_api_key(self, *, principal: Principal, api_key_id: UUID) -> None:
        row = await self.session.scalar(
            select(ApiKey).where(
                ApiKey.id == api_key_id,
                ApiKey.user_id == principal.user_id,
                ApiKey.revoked_at.is_(None),
            )
        )
        if row is None:
            raise AuthenticationError(str(api_key_id))
        row.revoked_at = datetime.now(timezone.utc)
        self._audit(
            principal,
            workspace_id=principal.workspace_id,
            action="api_key.revoked",
            resource_type="api_key",
            resource_id=str(row.id),
            details={},
        )
        await self.session.commit()

    async def list_audit(
        self,
        *,
        principal: Principal,
        limit: int,
        offset: int,
    ) -> tuple[list[AuditEvent], int]:
        filters = [AuditEvent.workspace_id == principal.workspace_id]
        items = list(
            (
                await self.session.scalars(
                    select(AuditEvent)
                    .where(*filters)
                    .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(AuditEvent).where(*filters)
        )
        return items, int(total or 0)

    def record_action(
        self,
        principal: Principal,
        *,
        action: str,
        resource_type: str,
        resource_id: UUID,
        details: dict | None = None,
    ) -> None:
        self._audit(
            principal,
            workspace_id=principal.workspace_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            details=details or {},
        )

    def _audit(
        self,
        principal: Principal,
        *,
        workspace_id: UUID,
        action: str,
        resource_type: str,
        resource_id: str,
        details: dict,
    ) -> None:
        self.session.add(
            AuditEvent(
                workspace_id=workspace_id,
                actor_user_id=principal.user_id,
                api_key_id=principal.api_key_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details,
            )
        )
