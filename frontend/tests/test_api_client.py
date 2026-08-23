"""Transport-level contracts for the Streamlit API client."""

import json
from dataclasses import FrozenInstanceError
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from api_client import ApiClient


class FakeResponse:
    def __init__(
        self,
        payload=b"{}",
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.payload = payload
        self.status = status
        self.headers = headers or {}
        self.closed = False

    def getcode(self) -> int:
        return self.status

    def read(self) -> bytes:
        return self.payload

    def close(self) -> None:
        self.closed = True


class FakeOpener:
    def __init__(self, *outcomes) -> None:
        self.outcomes = list(outcomes)
        self.calls = []

    def open(self, request, *, timeout: float):
        self.calls.append((request, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _http_error(status: int, body: dict, headers: dict[str, str] | None = None) -> HTTPError:
    message = Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return HTTPError(
        "http://api.test/failed",
        status,
        "failed",
        message,
        BytesIO(json.dumps(body).encode()),
    )


def test_get_encodes_query_and_preserves_response_metadata() -> None:
    response = FakeResponse(
        b'{"items":[],"total":0}',
        headers={"X-Trace-ID": "trace-1"},
    )
    opener = FakeOpener(response)
    client = ApiClient("http://api.test/", opener=opener, timeout_seconds=4)

    result = client.get(
        "/api/v1/training-runs",
        params={"status": "running", "limit": 25, "unused": None},
    )

    request, timeout = opener.calls[0]
    assert result.ok is True
    assert result.data == {"items": [], "total": 0}
    assert result.status_code == 200
    assert result.headers["x-trace-id"] == "trace-1"
    assert parse_qs(urlsplit(request.full_url).query) == {
        "status": ["running"],
        "limit": ["25"],
    }
    assert request.method == "GET"
    assert timeout == 4
    assert response.closed is True


def test_post_sends_json_and_returns_idempotency_headers() -> None:
    response = FakeResponse(
        b'{"id":"run-1"}',
        status=202,
        headers={"Idempotency-Replayed": "false", "Location": "/runs/run-1"},
    )
    opener = FakeOpener(response)
    client = ApiClient("http://api.test", opener=opener)

    result = client.create_training_run(
        "request-1",
        {"name": "baseline", "dataset": {}},
    )

    request, _ = opener.calls[0]
    assert request.method == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {
        "client_request_id": "request-1",
        "spec": {"name": "baseline", "dataset": {}},
    }
    assert result.status_code == 202
    assert result.headers["idempotency-replayed"] == "false"


def test_authentication_and_workspace_headers_are_attached_when_configured() -> None:
    opener = FakeOpener(FakeResponse())
    client = ApiClient(
        "http://api.test",
        opener=opener,
        api_key="secret-key",
        workspace_id="workspace-1",
    )

    client.get("/api/v1/me")

    request, _timeout = opener.calls[0]
    assert request.get_header("X-api-key") == "secret-key"
    assert request.get_header("X-workspace-id") == "workspace-1"


def test_structured_fastapi_http_error_remains_distinct_from_empty_data() -> None:
    error = _http_error(
        422,
        {
            "detail": {
                "code": "invalid_experiment_spec",
                "issues": [
                    {
                        "field": "dataset.training_end",
                        "message": "The target horizon is immature.",
                    }
                ],
            }
        },
    )
    result = ApiClient("http://api.test", opener=FakeOpener(error)).post(
        "/api/v1/training-runs",
        {},
    )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.kind == "http"
    assert result.error.status_code == 422
    assert result.error.retryable is False
    assert result.error.message == "dataset.training_end: The target horizon is immature."
    assert result.error.detail["code"] == "invalid_experiment_spec"


def test_retryable_http_and_network_failures_have_different_kinds() -> None:
    unavailable = ApiClient(
        "http://api.test",
        opener=FakeOpener(
            _http_error(
                503,
                {"status": "not_ready", "database": True, "feed": False},
            )
        ),
    ).get("/health/ready")
    network = ApiClient(
        "http://api.test",
        opener=FakeOpener(URLError("connection refused")),
    ).get("/health/live")

    assert unavailable.error is not None
    assert unavailable.error.kind == "http"
    assert unavailable.error.retryable is True
    assert unavailable.error.detail == {
        "status": "not_ready",
        "database": True,
        "feed": False,
    }
    assert network.error is not None
    assert network.error.kind == "network"
    assert network.error.retryable is True
    assert network.status_code is None


def test_invalid_success_json_is_an_explicit_non_retryable_failure() -> None:
    result = ApiClient(
        "http://api.test",
        opener=FakeOpener(FakeResponse(b"not-json")),
    ).get("/health/live")

    assert result.ok is False
    assert result.error is not None
    assert result.error.kind == "invalid_json"
    assert result.error.status_code == 200
    assert result.error.retryable is False


def test_results_and_errors_are_frozen_and_headers_are_read_only() -> None:
    result = ApiClient(
        "http://api.test",
        opener=FakeOpener(_http_error(404, {"detail": {"code": "missing"}})),
    ).get("/missing")

    assert result.error is not None
    with pytest.raises(FrozenInstanceError):
        result.ok = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.error.retryable = True  # type: ignore[misc]
    with pytest.raises(TypeError):
        result.headers["new"] = "value"  # type: ignore[index]


@pytest.mark.parametrize("timeout", [0, 0.09, 30.01])
def test_timeouts_are_bounded(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout must be between"):
        ApiClient("http://api.test", opener=FakeOpener(), timeout_seconds=timeout)


def test_v1_conveniences_cover_every_step_one_through_four_route() -> None:
    responses = [FakeResponse() for _ in range(12)]
    opener = FakeOpener(*responses)
    client = ApiClient("http://api.test", opener=opener)

    client.experiment_capabilities()
    client.validate_experiment_spec({"name": "draft"})
    client.create_training_run("request-1", {})
    client.list_training_runs(status="queued", limit=10, offset=5)
    client.get_training_run("run/1")
    client.cancel_training_run("run-1", reason="stop")
    client.get_training_dataset("run-1")
    client.list_model_artifacts(training_run_id="run-1", limit=10, offset=5)
    client.get_model_artifact("artifact-1")
    client.get_training_run_artifact("run-1")
    client.list_artifact_evaluations("artifact-1")
    client.list_artifact_predictions("artifact-1", partition="test", limit=20, offset=4)

    routes = [urlsplit(call[0].full_url) for call in opener.calls]
    assert [route.path for route in routes] == [
        "/api/v1/experiment-capabilities",
        "/api/v1/experiment-specs/validate",
        "/api/v1/training-runs",
        "/api/v1/training-runs",
        "/api/v1/training-runs/run%2F1",
        "/api/v1/training-runs/run-1/cancel",
        "/api/v1/training-runs/run-1/dataset",
        "/api/v1/model-artifacts",
        "/api/v1/model-artifacts/artifact-1",
        "/api/v1/training-runs/run-1/model-artifact",
        "/api/v1/model-artifacts/artifact-1/evaluations",
        "/api/v1/model-artifacts/artifact-1/predictions",
    ]
