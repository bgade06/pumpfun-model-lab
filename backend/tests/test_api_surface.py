"""Public route inventory after retirement of the autonomous bot API."""

from pumpfun_intelligence.main import app


def test_openapi_exposes_versioned_market_and_model_lab_resources() -> None:
    paths = set(app.openapi()["paths"])

    assert {
        "/health/live",
        "/health/ready",
        "/api/v1/market/summary",
        "/api/v1/market/tokens",
        "/api/v1/experiment-capabilities",
        "/api/v1/training-runs",
        "/api/v1/model-artifacts",
        "/api/v1/strategies",
        "/api/v1/paper-runs",
        "/api/v1/operations/status",
    } <= paths


def test_openapi_does_not_reintroduce_retired_bot_resources() -> None:
    paths = set(app.openapi()["paths"])

    assert not paths & {
        "/opportunities",
        "/wallet/creators",
        "/model/readiness",
        "/model/evaluation",
        "/paper/strategy",
        "/paper/trades",
    }
