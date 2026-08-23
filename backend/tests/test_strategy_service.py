"""Service checks for artifact-bound immutable strategy versions."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import Strategy, StrategyVersion
from pumpfun_intelligence.paper.api_schemas import (
    StrategyCreateRequest,
    StrategyVersionCreateRequest,
)
from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.repository import StrategyVersionCreateResult
from pumpfun_intelligence.paper.service import (
    InvalidStrategySpecError,
    ModelArtifactNotFoundError,
    StrategyIdempotencyConflictError,
    StrategyNotFoundError,
    StrategyService,
)

NOW = datetime(2026, 8, 22, 12, 0, tzinfo=timezone.utc)


def _artifact(
    artifact_id: UUID,
    *,
    finalized: bool = True,
    scoring_version: str = "uncalibrated_logistic_score",
    feature_catalog_version: str = "feature_catalog_v2",
    selected_feature_keys: list[str] | None = None,
):
    return SimpleNamespace(
        id=artifact_id,
        artifact_fingerprint="a" * 64,
        feature_catalog_version=feature_catalog_version,
        feature_schema_version="causal_features_v1",
        selected_feature_keys=selected_feature_keys or ["net_sol_flow", "creator_sold"],
        scoring_version=scoring_version,
        finalized_at=NOW if finalized else None,
    )


def _spec(
    artifact_id: UUID,
    *,
    name: str = "Launch momentum",
    score_threshold: str = "0.70",
) -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(
        {
            "name": name,
            "model_artifact_id": str(artifact_id),
            "prediction": {"score_threshold": score_threshold},
            "entry": {
                "predicates": [
                    {
                        "kind": "numeric",
                        "feature_key": "net_sol_flow",
                        "operator": "gte",
                        "value": "5",
                    },
                    {
                        "kind": "boolean",
                        "feature_key": "creator_sold",
                        "operator": "eq",
                        "value": False,
                    },
                ]
            },
            "sizing": {"notional_sol": "0.05"},
            "exit": {
                "hard_loss_fraction": "0.30",
                "take_profit_levels": [
                    {
                        "price_multiple": "1.20",
                        "fraction_of_initial_quantity": "0.40",
                    }
                ],
                "trailing_drawdown_fraction": "0.20",
                "max_hold_seconds": 3600,
            },
            "portfolio_risk": {
                "max_open_positions": 5,
                "max_gross_exposure_sol": "0.25",
                "max_daily_loss_sol": "0.10",
                "minimum_cash_reserve_sol": "0.01",
            },
            "execution": {
                "fee_bps": "30",
                "slippage_bps": "150",
                "priority_fee_sol": "0.0001",
            },
        }
    )


class FakeStrategyRepository:
    """Stateful service fake; PostgreSQL invariants have separate integration tests."""

    def __init__(self, *artifacts) -> None:
        self.workspace_id = DEFAULT_WORKSPACE_ID
        self.artifacts = {artifact.id: artifact for artifact in artifacts}
        self.strategies: dict[UUID, Strategy] = {}
        self.versions: dict[UUID, StrategyVersion] = {}
        self.requests: dict[UUID, tuple[Strategy, StrategyVersion]] = {}

    async def finalized_artifact(self, artifact_id: UUID):
        artifact = self.artifacts.get(artifact_id)
        if artifact is None or artifact.finalized_at is None:
            return None
        return artifact

    async def request_version(
        self,
        client_request_id: UUID,
    ) -> tuple[Strategy, StrategyVersion] | None:
        return self.requests.get(client_request_id)

    async def create_initial_version(
        self,
        *,
        strategy: Strategy,
        version: StrategyVersion,
    ) -> StrategyVersionCreateResult:
        strategy.created_at = NOW
        version.created_at = NOW
        self.strategies[strategy.id] = strategy
        self.versions[version.id] = version
        self.requests[version.client_request_id] = (strategy, version)
        return StrategyVersionCreateResult(strategy, version, replayed=False)

    async def create_next_version(self, **values) -> StrategyVersionCreateResult | None:
        existing = self.requests.get(values["client_request_id"])
        if existing is not None:
            return StrategyVersionCreateResult(*existing, replayed=True)
        strategy = self.strategies.get(values["strategy_id"])
        if strategy is None:
            return None
        number = 1 + max(
            (
                version.version
                for version in self.versions.values()
                if version.strategy_id == strategy.id
            ),
            default=0,
        )
        version = StrategyVersion(
            id=values["version_id"],
            strategy_id=strategy.id,
            workspace_id=self.workspace_id,
            client_request_id=values["client_request_id"],
            version=number,
            model_artifact_id=values["model_artifact_id"],
            strategy_schema_version=values["strategy_schema_version"],
            feature_catalog_version=values["feature_catalog_version"],
            feature_schema_version=values["feature_schema_version"],
            normalized_spec=values["normalized_spec"],
            spec_hash=values["spec_hash"],
            version_fingerprint=values["fingerprint_for_version"](number),
            created_at=NOW,
        )
        self.versions[version.id] = version
        self.requests[version.client_request_id] = (strategy, version)
        return StrategyVersionCreateResult(strategy, version, replayed=False)

    async def get_strategy(self, strategy_id: UUID):
        return self.strategies.get(strategy_id)

    async def get_version(self, version_id: UUID):
        return self.versions.get(version_id)

    async def list_strategies(self, *, limit: int, offset: int):
        rows = list(self.strategies.values())
        return rows[offset : offset + limit], len(rows)

    async def list_versions(self, strategy_id: UUID, *, limit: int, offset: int):
        rows = sorted(
            (version for version in self.versions.values() if version.strategy_id == strategy_id),
            key=lambda version: version.version,
            reverse=True,
        )
        return rows[offset : offset + limit], len(rows)


def _service(repository: FakeStrategyRepository) -> StrategyService:
    return StrategyService(repository)  # type: ignore[arg-type]


async def test_initial_create_replays_only_the_exact_request() -> None:
    artifact_id = uuid4()
    service = _service(FakeStrategyRepository(_artifact(artifact_id)))
    request_id = uuid4()
    request = StrategyCreateRequest(
        client_request_id=request_id,
        spec=_spec(artifact_id),
    )

    created = await service.create(request)
    replayed = await service.create(request)

    assert created.replayed is False
    assert replayed.replayed is True
    assert replayed.strategy.id == created.strategy.id
    assert replayed.version.id == created.version.id
    assert replayed.version.version == 1

    changed = StrategyCreateRequest(
        client_request_id=request_id,
        spec=_spec(artifact_id, score_threshold="0.75"),
    )
    with pytest.raises(StrategyIdempotencyConflictError):
        await service.create(changed)


async def test_new_versions_are_sequential_replay_safe_and_name_pinned() -> None:
    artifact_id = uuid4()
    service = _service(FakeStrategyRepository(_artifact(artifact_id)))
    initial = await service.create(
        StrategyCreateRequest(client_request_id=uuid4(), spec=_spec(artifact_id))
    )
    version_request_id = uuid4()
    request = StrategyVersionCreateRequest(
        client_request_id=version_request_id,
        spec=_spec(artifact_id, name="  Launch   momentum  ", score_threshold="0.75"),
    )

    created = await service.create_version(initial.strategy.id, request)
    replayed = await service.create_version(initial.strategy.id, request)

    assert created.version.version == 2
    assert created.version.strategy_id == initial.strategy.id
    assert replayed.replayed is True
    assert replayed.version.id == created.version.id

    conflict = StrategyVersionCreateRequest(
        client_request_id=version_request_id,
        spec=_spec(artifact_id, score_threshold="0.80"),
    )
    with pytest.raises(StrategyIdempotencyConflictError):
        await service.create_version(initial.strategy.id, conflict)

    renamed = StrategyVersionCreateRequest(
        client_request_id=uuid4(),
        spec=_spec(artifact_id, name="Different family"),
    )
    with pytest.raises(InvalidStrategySpecError) as exc_info:
        await service.create_version(initial.strategy.id, renamed)
    assert [issue.code for issue in exc_info.value.issues] == ["strategy_name_mismatch"]

    with pytest.raises(StrategyNotFoundError):
        await service.create_version(
            uuid4(), request.model_copy(update={"client_request_id": uuid4()})
        )


@pytest.mark.parametrize("present, finalized", [(False, False), (True, False)])
async def test_missing_or_unfinalized_artifacts_cannot_author_strategies(
    present: bool,
    finalized: bool,
) -> None:
    artifact_id = uuid4()
    artifacts = [_artifact(artifact_id, finalized=finalized)] if present else []
    service = _service(FakeStrategyRepository(*artifacts))

    with pytest.raises(ModelArtifactNotFoundError):
        await service.create(
            StrategyCreateRequest(client_request_id=uuid4(), spec=_spec(artifact_id))
        )


async def test_unknown_artifact_scoring_versions_are_rejected_explicitly() -> None:
    artifact_id = uuid4()
    service = _service(
        FakeStrategyRepository(_artifact(artifact_id, scoring_version="calibrated_probability_v2"))
    )

    with pytest.raises(InvalidStrategySpecError) as exc_info:
        await service.create(
            StrategyCreateRequest(client_request_id=uuid4(), spec=_spec(artifact_id))
        )

    assert [issue.code for issue in exc_info.value.issues] == [
        "unsupported_artifact_scoring_version"
    ]
    assert exc_info.value.issues[0].field == "model_artifact_id"


async def test_artifact_catalog_and_selected_features_must_match() -> None:
    artifact_id = uuid4()
    service = _service(
        FakeStrategyRepository(
            _artifact(
                artifact_id,
                feature_catalog_version="future_catalog",
                selected_feature_keys=["net_sol_flow"],
            )
        )
    )

    with pytest.raises(InvalidStrategySpecError) as exc_info:
        await service.create(
            StrategyCreateRequest(client_request_id=uuid4(), spec=_spec(artifact_id))
        )

    assert {issue.code for issue in exc_info.value.issues} == {
        "artifact_feature_catalog_mismatch",
        "entry_feature_not_in_artifact",
    }
