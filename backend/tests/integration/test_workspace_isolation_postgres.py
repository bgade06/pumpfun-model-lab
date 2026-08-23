"""PostgreSQL acceptance checks for authentication and tenant isolation."""

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.auth.service import (
    AuthenticationService,
    AuthorizationError,
    Principal,
    WorkspaceService,
    api_key_digest,
    generate_api_key,
)
from pumpfun_intelligence.db.models import (
    ApiKey,
    AuditEvent,
    User,
    Workspace,
    WorkspaceMembership,
)
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import TrainingRunService

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)


def _request(client_request_id) -> TrainingRunCreateRequest:
    return TrainingRunCreateRequest.model_validate(
        {
            "client_request_id": str(client_request_id),
            "spec": {
                "name": "workspace isolation",
                "dataset": {
                    "training_start": "2026-06-01T00:00:00Z",
                    "training_end": "2026-07-01T00:00:00Z",
                },
            },
        }
    )


async def test_api_key_membership_and_training_runs_are_workspace_scoped() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    user_id = uuid4()
    workspace_a = uuid4()
    workspace_b = uuid4()
    plaintext = generate_api_key()
    key_id = uuid4()
    nonce = uuid4().hex
    try:
        async with sessions() as session:
            session.add_all(
                [
                    User(
                        id=user_id,
                        email=f"isolation-{nonce}@example.invalid",
                        display_name="Isolation test",
                        is_active=True,
                    ),
                    Workspace(id=workspace_a, slug=f"a-{nonce}", name="Workspace A"),
                    Workspace(id=workspace_b, slug=f"b-{nonce}", name="Workspace B"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    WorkspaceMembership(
                        workspace_id=workspace_a,
                        user_id=user_id,
                        role="owner",
                    ),
                    ApiKey(
                        id=key_id,
                        user_id=user_id,
                        name="integration",
                        key_prefix=plaintext[:16],
                        key_hash=api_key_digest(plaintext),
                    ),
                ]
            )
            await session.commit()

        async with sessions() as session:
            principal = await AuthenticationService(session).authenticate(
                api_key=plaintext,
                requested_workspace_id=workspace_a,
                auth_required=True,
            )
            assert principal.workspace_id == workspace_a
            with pytest.raises(AuthorizationError):
                await AuthenticationService(session).authenticate(
                    api_key=plaintext,
                    requested_workspace_id=workspace_b,
                    auth_required=True,
                )

        request_id = uuid4()
        cutoff = datetime(2026, 8, 22, tzinfo=timezone.utc)
        async with sessions() as session:
            run_a = await TrainingRunService(
                TrainingRunRepository(session, workspace_id=workspace_a),
                clock=lambda: cutoff,
            ).create(_request(request_id), actor=principal.actor)
        async with sessions() as session:
            run_b = await TrainingRunService(
                TrainingRunRepository(session, workspace_id=workspace_b),
                clock=lambda: cutoff,
            ).create(_request(request_id), actor="integration:workspace-b")

        assert run_a.run.id != run_b.run.id
        async with sessions() as session:
            repository_a = TrainingRunRepository(session, workspace_id=workspace_a)
            repository_b = TrainingRunRepository(session, workspace_id=workspace_b)
            assert await repository_a.get(run_a.run.id) is not None
            assert await repository_a.get(run_b.run.id) is None
            assert await repository_b.get(run_a.run.id) is None
            assert await repository_b.get(run_b.run.id) is not None

        async with sessions() as session:
            await TrainingRunService(
                TrainingRunRepository(session, workspace_id=workspace_a)
            ).cancel(run_a.run.id, reason="integration fixture complete", actor=principal.actor)
        async with sessions() as session:
            await TrainingRunService(
                TrainingRunRepository(session, workspace_id=workspace_b)
            ).cancel(
                run_b.run.id,
                reason="integration fixture complete",
                actor="integration:workspace-b",
            )

        async with sessions() as session:
            workspace_service = WorkspaceService(session)
            audit_principal = Principal(
                user_id=user_id,
                workspace_id=workspace_a,
                role="owner",
                api_key_id=key_id,
            )
            workspace_service.record_action(
                audit_principal,
                action="integration.checked",
                resource_type="training_run",
                resource_id=run_a.run.id,
            )
            await session.commit()
            audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "integration.checked",
                    AuditEvent.workspace_id == workspace_a,
                    AuditEvent.actor_user_id == user_id,
                    AuditEvent.resource_id == str(run_a.run.id),
                )
            )
            assert audit is not None and audit.actor_user_id == user_id
            with pytest.raises(DBAPIError, match="immutable"):
                await session.execute(
                    update(AuditEvent).where(AuditEvent.id == audit.id).values(action="mutated")
                )
                await session.commit()
            await session.rollback()
    finally:
        await engine.dispose()
