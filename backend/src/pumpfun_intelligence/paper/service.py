"""Application service for artifact-bound immutable strategy versions."""

from types import MappingProxyType
from uuid import UUID, uuid4

from pumpfun_intelligence.db.models import ModelArtifact, Strategy, StrategyVersion
from pumpfun_intelligence.paper.api_schemas import (
    StrategyCreateRequest,
    StrategyVersionCreateRequest,
)
from pumpfun_intelligence.paper.contracts import (
    UNCALIBRATED_SCORE_SEMANTICS,
    StrategyArtifactContext,
    StrategyValidationIssue,
)
from pumpfun_intelligence.paper.repository import (
    StrategyRepository,
    StrategyVersionCreateResult,
)
from pumpfun_intelligence.paper.strategy import (
    normalized_strategy_spec,
    strategy_spec_hash,
    strategy_version_fingerprint,
    validate_strategy_spec,
)

_ARTIFACT_SCORE_SEMANTICS = MappingProxyType(
    {UNCALIBRATED_SCORE_SEMANTICS: UNCALIBRATED_SCORE_SEMANTICS}
)


class StrategyNotFoundError(Exception):
    pass


class ModelArtifactNotFoundError(Exception):
    pass


class InvalidStrategySpecError(Exception):
    def __init__(self, issues: list[StrategyValidationIssue]) -> None:
        self.issues = issues
        super().__init__("strategy specification is not executable")


class StrategyIdempotencyConflictError(Exception):
    pass


class StrategyService:
    def __init__(self, repository: StrategyRepository) -> None:
        self.repository = repository

    async def create(self, request: StrategyCreateRequest) -> StrategyVersionCreateResult:
        artifact, normalized, spec_hash = await self._validated_identity(request.spec)
        existing = await self.repository.request_version(request.client_request_id)
        if existing is not None:
            return self._exact_replay(
                existing,
                client_request_id=request.client_request_id,
                strategy_id=None,
                name=request.spec.name,
                artifact_id=artifact.id,
                spec_hash=spec_hash,
                initial=True,
            )

        strategy_id = uuid4()
        strategy = Strategy(
            id=strategy_id,
            workspace_id=self.repository.workspace_id,
            client_request_id=request.client_request_id,
            name=request.spec.name,
        )
        version = StrategyVersion(
            id=uuid4(),
            strategy_id=strategy_id,
            workspace_id=self.repository.workspace_id,
            client_request_id=request.client_request_id,
            version=1,
            model_artifact_id=artifact.id,
            strategy_schema_version=request.spec.schema_version,
            feature_catalog_version=request.spec.feature_catalog_version,
            feature_schema_version=request.spec.feature_schema_version,
            normalized_spec=normalized,
            spec_hash=spec_hash,
            version_fingerprint=strategy_version_fingerprint(
                request.spec,
                strategy_id=strategy_id,
                version=1,
                artifact_fingerprint=artifact.artifact_fingerprint,
            ),
        )
        result = await self.repository.create_initial_version(
            strategy=strategy,
            version=version,
        )
        if result.replayed:
            return self._exact_replay(
                (result.strategy, result.version),
                client_request_id=request.client_request_id,
                strategy_id=None,
                name=request.spec.name,
                artifact_id=artifact.id,
                spec_hash=spec_hash,
                initial=True,
            )
        return result

    async def create_version(
        self,
        strategy_id: UUID,
        request: StrategyVersionCreateRequest,
    ) -> StrategyVersionCreateResult:
        artifact, normalized, spec_hash = await self._validated_identity(request.spec)
        strategy = await self.repository.get_strategy(strategy_id)
        if strategy is None:
            raise StrategyNotFoundError(str(strategy_id))
        if request.spec.name != strategy.name:
            raise InvalidStrategySpecError(
                [
                    StrategyValidationIssue(
                        code="strategy_name_mismatch",
                        field="name",
                        message="A new version must retain its strategy family's name.",
                    )
                ]
            )

        existing = await self.repository.request_version(request.client_request_id)
        if existing is not None:
            return self._exact_replay(
                existing,
                client_request_id=request.client_request_id,
                strategy_id=strategy_id,
                name=strategy.name,
                artifact_id=artifact.id,
                spec_hash=spec_hash,
                initial=False,
            )

        result = await self.repository.create_next_version(
            strategy_id=strategy_id,
            client_request_id=request.client_request_id,
            model_artifact_id=artifact.id,
            strategy_schema_version=request.spec.schema_version,
            feature_catalog_version=request.spec.feature_catalog_version,
            feature_schema_version=request.spec.feature_schema_version,
            normalized_spec=normalized,
            spec_hash=spec_hash,
            fingerprint_for_version=lambda version: strategy_version_fingerprint(
                request.spec,
                strategy_id=strategy_id,
                version=version,
                artifact_fingerprint=artifact.artifact_fingerprint,
            ),
            version_id=uuid4(),
        )
        if result is None:
            raise StrategyNotFoundError(str(strategy_id))
        if result.replayed:
            return self._exact_replay(
                (result.strategy, result.version),
                client_request_id=request.client_request_id,
                strategy_id=strategy_id,
                name=strategy.name,
                artifact_id=artifact.id,
                spec_hash=spec_hash,
                initial=False,
            )
        return result

    async def _validated_identity(self, spec):
        artifact = await self.repository.finalized_artifact(spec.model_artifact_id)
        if artifact is None:
            raise ModelArtifactNotFoundError(str(spec.model_artifact_id))
        context = self._artifact_context(artifact)
        validation = validate_strategy_spec(spec, artifact=context)
        if not validation.valid:
            raise InvalidStrategySpecError(validation.errors)
        return (
            artifact,
            normalized_strategy_spec(validation.normalized_spec),
            strategy_spec_hash(spec),
        )

    @staticmethod
    def _artifact_context(artifact: ModelArtifact) -> StrategyArtifactContext:
        score_semantics = _ARTIFACT_SCORE_SEMANTICS.get(artifact.scoring_version)
        if score_semantics is None:
            raise InvalidStrategySpecError(
                [
                    StrategyValidationIssue(
                        code="unsupported_artifact_scoring_version",
                        field="model_artifact_id",
                        message=(
                            "The model artifact uses an unsupported scoring version: "
                            f"{artifact.scoring_version}."
                        ),
                    )
                ]
            )
        return StrategyArtifactContext(
            model_artifact_id=artifact.id,
            artifact_fingerprint=artifact.artifact_fingerprint,
            feature_catalog_version=artifact.feature_catalog_version,
            feature_schema_version=artifact.feature_schema_version,
            selected_feature_keys=list(artifact.selected_feature_keys),
            score_semantics=score_semantics,
        )

    @staticmethod
    def _exact_replay(
        existing: tuple[Strategy, StrategyVersion],
        *,
        client_request_id: UUID,
        strategy_id: UUID | None,
        name: str,
        artifact_id: UUID,
        spec_hash: str,
        initial: bool,
    ) -> StrategyVersionCreateResult:
        strategy, version = existing
        matches = (
            version.client_request_id == client_request_id
            and version.model_artifact_id == artifact_id
            and version.spec_hash == spec_hash
            and strategy.name == name
            and (strategy_id is None or strategy.id == strategy_id)
            and (not initial or strategy.client_request_id == client_request_id)
            and (not initial or version.version == 1)
        )
        if not matches:
            raise StrategyIdempotencyConflictError(str(client_request_id))
        return StrategyVersionCreateResult(strategy, version, replayed=True)

    async def list_strategies(self, *, limit: int, offset: int):
        return await self.repository.list_strategies(limit=limit, offset=offset)

    async def get_strategy(self, strategy_id: UUID) -> Strategy:
        strategy = await self.repository.get_strategy(strategy_id)
        if strategy is None:
            raise StrategyNotFoundError(str(strategy_id))
        return strategy

    async def list_versions(self, strategy_id: UUID, *, limit: int, offset: int):
        if await self.repository.get_strategy(strategy_id) is None:
            raise StrategyNotFoundError(str(strategy_id))
        return await self.repository.list_versions(strategy_id, limit=limit, offset=offset)

    async def get_version(self, version_id: UUID) -> StrategyVersion:
        version = await self.repository.get_version(version_id)
        if version is None:
            raise StrategyNotFoundError(str(version_id))
        return version
