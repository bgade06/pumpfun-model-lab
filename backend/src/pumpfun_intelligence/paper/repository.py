"""PostgreSQL persistence for immutable strategy authoring and paper ledgers."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    ModelArtifact,
    Strategy,
    StrategyVersion,
    TrainingRun,
)


@dataclass(frozen=True)
class StrategyVersionCreateResult:
    strategy: Strategy
    version: StrategyVersion
    replayed: bool


class StrategyRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id

    async def finalized_artifact(self, artifact_id: UUID) -> Optional[ModelArtifact]:
        return await self.session.scalar(
            select(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(
                ModelArtifact.id == artifact_id,
                ModelArtifact.finalized_at.is_not(None),
                TrainingRun.workspace_id == self.workspace_id,
            )
        )

    async def request_version(
        self,
        client_request_id: UUID,
    ) -> tuple[Strategy, StrategyVersion] | None:
        row = (
            await self.session.execute(
                select(Strategy, StrategyVersion)
                .join(StrategyVersion, StrategyVersion.strategy_id == Strategy.id)
                .where(
                    StrategyVersion.workspace_id == self.workspace_id,
                    StrategyVersion.client_request_id == client_request_id,
                )
            )
        ).one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def create_initial_version(
        self,
        *,
        strategy: Strategy,
        version: StrategyVersion,
    ) -> StrategyVersionCreateResult:
        """Commit a strategy and v1 atomically, replaying a raced request key."""
        self.session.add_all([strategy, version])
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.request_version(version.client_request_id)
            if existing is None:
                raise
            return StrategyVersionCreateResult(*existing, replayed=True)
        await self.session.refresh(strategy)
        await self.session.refresh(version)
        return StrategyVersionCreateResult(strategy, version, replayed=False)

    async def create_next_version(
        self,
        *,
        strategy_id: UUID,
        client_request_id: UUID,
        model_artifact_id: UUID,
        strategy_schema_version: str,
        feature_catalog_version: str,
        feature_schema_version: str,
        normalized_spec: dict[str, object],
        spec_hash: str,
        fingerprint_for_version: Callable[[int], str],
        version_id: UUID,
    ) -> StrategyVersionCreateResult | None:
        """Serialize version allocation on the stable strategy identity."""
        existing = await self.request_version(client_request_id)
        if existing is not None:
            return StrategyVersionCreateResult(*existing, replayed=True)

        strategy = await self.session.scalar(
            select(Strategy)
            .where(
                Strategy.id == strategy_id,
                Strategy.workspace_id == self.workspace_id,
            )
            .with_for_update()
        )
        if strategy is None:
            return None

        # Invariant: the parent lock makes the next sequential version race-free.
        latest = await self.session.scalar(
            select(func.max(StrategyVersion.version)).where(
                StrategyVersion.strategy_id == strategy_id
            )
        )
        number = int(latest or 0) + 1
        version = StrategyVersion(
            id=version_id,
            strategy_id=strategy_id,
            workspace_id=self.workspace_id,
            client_request_id=client_request_id,
            version=number,
            model_artifact_id=model_artifact_id,
            strategy_schema_version=strategy_schema_version,
            feature_catalog_version=feature_catalog_version,
            feature_schema_version=feature_schema_version,
            normalized_spec=normalized_spec,
            spec_hash=spec_hash,
            version_fingerprint=fingerprint_for_version(number),
        )
        self.session.add(version)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raced = await self.request_version(client_request_id)
            if raced is None:
                raise
            return StrategyVersionCreateResult(*raced, replayed=True)
        await self.session.refresh(strategy)
        await self.session.refresh(version)
        return StrategyVersionCreateResult(strategy, version, replayed=False)

    async def get_strategy(self, strategy_id: UUID) -> Optional[Strategy]:
        return await self.session.scalar(
            select(Strategy).where(
                Strategy.id == strategy_id,
                Strategy.workspace_id == self.workspace_id,
            )
        )

    async def get_version(self, version_id: UUID) -> Optional[StrategyVersion]:
        return await self.session.scalar(
            select(StrategyVersion).where(
                StrategyVersion.id == version_id,
                StrategyVersion.workspace_id == self.workspace_id,
            )
        )

    async def list_strategies(
        self,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[Strategy], int]:
        filters = [Strategy.workspace_id == self.workspace_id]
        rows = await self.session.scalars(
            select(Strategy)
            .where(*filters)
            .order_by(Strategy.created_at.desc(), Strategy.id.desc())
            .offset(offset)
            .limit(limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(Strategy).where(*filters)
        )
        return list(rows.all()), int(total or 0)

    async def list_versions(
        self,
        strategy_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[StrategyVersion], int]:
        filters = [
            StrategyVersion.strategy_id == strategy_id,
            StrategyVersion.workspace_id == self.workspace_id,
        ]
        rows = await self.session.scalars(
            select(StrategyVersion)
            .where(*filters)
            .order_by(StrategyVersion.version.desc())
            .offset(offset)
            .limit(limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(StrategyVersion).where(*filters)
        )
        return list(rows.all()), int(total or 0)
