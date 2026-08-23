"""HTTP checks for strategy capabilities, validation, and immutable versions."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI

from pumpfun_intelligence.api.strategy_dependencies import get_strategy_service
from pumpfun_intelligence.api.strategy_routes import router
from pumpfun_intelligence.auth.constants import DEFAULT_USER_ID, DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.auth.dependencies import get_principal
from pumpfun_intelligence.auth.service import Principal
from pumpfun_intelligence.db.models import Strategy, StrategyVersion
from pumpfun_intelligence.paper.contracts import StrategyValidationIssue
from pumpfun_intelligence.paper.repository import StrategyVersionCreateResult
from pumpfun_intelligence.paper.service import (
    InvalidStrategySpecError,
    ModelArtifactNotFoundError,
    StrategyIdempotencyConflictError,
    StrategyNotFoundError,
)

NOW = datetime(2026, 8, 22, 12, 0, tzinfo=timezone.utc)


def _spec_payload(artifact_id: UUID, *, feature_key: str = "net_sol_flow") -> dict:
    return {
        "name": "Launch momentum",
        "model_artifact_id": str(artifact_id),
        "prediction": {"score_threshold": "0.70"},
        "entry": {
            "predicates": [
                {
                    "kind": "numeric",
                    "feature_key": feature_key,
                    "operator": "gte",
                    "value": "5",
                }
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


class FakeStrategyService:
    def __init__(self) -> None:
        self.artifact_id = uuid4()
        self.strategy = Strategy(
            id=uuid4(),
            workspace_id=DEFAULT_WORKSPACE_ID,
            client_request_id=uuid4(),
            name="Launch momentum",
            created_at=NOW,
        )
        self.version = self._version(1)
        self.next_version = self._version(2)
        self.create_replayed = False
        self.version_replayed = False
        self.create_error: Exception | None = None
        self.version_error: Exception | None = None
        self.lookup_error: Exception | None = None
        self.list_args: dict[str, int] | None = None
        self.version_list_args: dict[str, object] | None = None

    def _version(self, number: int) -> StrategyVersion:
        return StrategyVersion(
            id=uuid4(),
            strategy_id=self.strategy.id,
            workspace_id=DEFAULT_WORKSPACE_ID,
            client_request_id=uuid4(),
            version=number,
            model_artifact_id=self.artifact_id,
            strategy_schema_version="paper_strategy_v1",
            feature_catalog_version="feature_catalog_v2",
            feature_schema_version="causal_features_v1",
            normalized_spec=_spec_payload(self.artifact_id),
            spec_hash=str(number) * 64,
            version_fingerprint="f" * 64,
            created_at=NOW,
        )

    async def create(self, _request):
        if self.create_error is not None:
            raise self.create_error
        return StrategyVersionCreateResult(
            self.strategy,
            self.version,
            replayed=self.create_replayed,
        )

    async def create_version(self, _strategy_id, _request):
        if self.version_error is not None:
            raise self.version_error
        return StrategyVersionCreateResult(
            self.strategy,
            self.next_version,
            replayed=self.version_replayed,
        )

    async def list_strategies(self, *, limit: int, offset: int):
        self.list_args = {"limit": limit, "offset": offset}
        return [self.strategy], 1

    async def get_strategy(self, _strategy_id):
        if self.lookup_error is not None:
            raise self.lookup_error
        return self.strategy

    async def list_versions(self, strategy_id, *, limit: int, offset: int):
        if self.lookup_error is not None:
            raise self.lookup_error
        self.version_list_args = {
            "strategy_id": strategy_id,
            "limit": limit,
            "offset": offset,
        }
        return [self.next_version, self.version], 2

    async def get_version(self, _version_id):
        if self.lookup_error is not None:
            raise self.lookup_error
        return self.version


def _app(service: FakeStrategyService) -> FastAPI:
    app = FastAPI()
    app.include_router(router)

    async def override_service():
        yield service

    async def override_principal() -> Principal:
        return Principal(
            user_id=DEFAULT_USER_ID,
            workspace_id=DEFAULT_WORKSPACE_ID,
            role="owner",
            api_key_id=None,
        )

    app.dependency_overrides[get_strategy_service] = override_service
    app.dependency_overrides[get_principal] = override_principal
    return app


async def test_capabilities_and_pure_validation_are_discoverable() -> None:
    service = FakeStrategyService()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(service)),
        base_url="http://test",
    ) as client:
        capabilities = await client.get("/api/v1/strategy-capabilities")
        valid = await client.post(
            "/api/v1/strategy-specs/validate",
            json=_spec_payload(service.artifact_id),
        )
        invalid = await client.post(
            "/api/v1/strategy-specs/validate",
            json=_spec_payload(service.artifact_id, feature_key="not_ingested"),
        )

    assert capabilities.status_code == 200
    assert capabilities.json()["strategy_schema_version"] == "paper_strategy_v1"
    assert capabilities.json()["prediction"]["calibrated_probability"] is False
    assert capabilities.json()["entry"]["maximum_predicates"] == 32
    assert valid.status_code == 200
    assert valid.json()["valid"] is True
    assert valid.json()["warnings"][0]["code"] == "uncalibrated_score"
    assert invalid.status_code == 200
    assert invalid.json()["valid"] is False
    assert invalid.json()["errors"][0]["code"] == "unknown_entry_feature"


async def test_create_routes_publish_locations_status_and_replay_headers() -> None:
    service = FakeStrategyService()
    app = _app(service)
    create_payload = {
        "client_request_id": str(uuid4()),
        "spec": _spec_payload(service.artifact_id),
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post("/api/v1/strategies", json=create_payload)
        service.create_replayed = True
        replayed = await client.post("/api/v1/strategies", json=create_payload)

        version_payload = {
            "client_request_id": str(uuid4()),
            "spec": _spec_payload(service.artifact_id),
        }
        version_created = await client.post(
            f"/api/v1/strategies/{service.strategy.id}/versions",
            json=version_payload,
        )
        service.version_replayed = True
        version_replayed = await client.post(
            f"/api/v1/strategies/{service.strategy.id}/versions",
            json=version_payload,
        )

    assert created.status_code == 201
    assert created.headers["location"] == f"/api/v1/strategies/{service.strategy.id}"
    assert created.headers["idempotency-replayed"] == "false"
    assert created.json()["version"]["version"] == 1
    assert replayed.status_code == 200
    assert replayed.headers["idempotency-replayed"] == "true"

    assert version_created.status_code == 201
    assert version_created.headers["location"] == (
        f"/api/v1/strategy-versions/{service.next_version.id}"
    )
    assert version_created.headers["idempotency-replayed"] == "false"
    assert version_replayed.status_code == 200
    assert version_replayed.headers["idempotency-replayed"] == "true"


async def test_list_and_detail_routes_preserve_identity_and_pagination() -> None:
    service = FakeStrategyService()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(service)),
        base_url="http://test",
    ) as client:
        listed = await client.get("/api/v1/strategies", params={"limit": 10, "offset": 2})
        detail = await client.get(f"/api/v1/strategies/{service.strategy.id}")
        versions = await client.get(
            f"/api/v1/strategies/{service.strategy.id}/versions",
            params={"limit": 20, "offset": 1},
        )
        version = await client.get(f"/api/v1/strategy-versions/{service.version.id}")

    assert listed.status_code == detail.status_code == versions.status_code == 200
    assert version.status_code == 200
    assert listed.json()["items"][0]["id"] == str(service.strategy.id)
    assert listed.json()["total"] == 1
    assert detail.json()["name"] == "Launch momentum"
    assert versions.json()["total"] == 2
    assert versions.json()["items"][0]["version"] == 2
    assert version.json()["model_artifact_id"] == str(service.artifact_id)
    assert service.list_args == {"limit": 10, "offset": 2}
    assert service.version_list_args == {
        "strategy_id": service.strategy.id,
        "limit": 20,
        "offset": 1,
    }


async def test_authoring_errors_have_stable_machine_readable_responses() -> None:
    service = FakeStrategyService()
    payload = {
        "client_request_id": str(uuid4()),
        "spec": _spec_payload(service.artifact_id),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(service)),
        base_url="http://test",
    ) as client:
        service.create_error = ModelArtifactNotFoundError()
        missing_artifact = await client.post("/api/v1/strategies", json=payload)

        service.create_error = InvalidStrategySpecError(
            [
                StrategyValidationIssue(
                    code="unsupported_artifact_scoring_version",
                    field="model_artifact_id",
                    message="Unsupported scoring version.",
                )
            ]
        )
        unsupported_artifact = await client.post("/api/v1/strategies", json=payload)

        service.create_error = StrategyIdempotencyConflictError()
        conflict = await client.post("/api/v1/strategies", json=payload)

        service.lookup_error = StrategyNotFoundError()
        missing_strategy = await client.get(f"/api/v1/strategies/{uuid4()}")
        missing_version = await client.get(f"/api/v1/strategy-versions/{uuid4()}")

    assert missing_artifact.status_code == 404
    assert missing_artifact.json()["detail"]["code"] == "model_artifact_not_found"
    assert unsupported_artifact.status_code == 422
    assert unsupported_artifact.json()["detail"]["issues"][0]["code"] == (
        "unsupported_artifact_scoring_version"
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "idempotency_conflict"
    assert missing_strategy.status_code == 404
    assert missing_strategy.json()["detail"]["code"] == "strategy_not_found"
    assert missing_version.status_code == 404
    assert missing_version.json()["detail"]["code"] == "strategy_version_not_found"
