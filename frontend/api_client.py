"""Small synchronous HTTP client for the Streamlit presentation layer."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Generic, Literal, TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ResponseData = TypeVar("ResponseData")
ErrorKind = Literal["http", "network", "invalid_json"]
OpenUrl = Callable[..., Any]

DEFAULT_API_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT_SECONDS = 6.0
MIN_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 30.0
_RETRYABLE_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}


@dataclass(frozen=True)
class ApiError:
    """A transport or API failure safe for presentation to a user."""

    message: str
    detail: Any
    status_code: int | None
    kind: ErrorKind
    retryable: bool


@dataclass(frozen=True)
class ApiResult(Generic[ResponseData]):
    """One explicit success or failure from the backend."""

    ok: bool
    data: ResponseData | None
    error: ApiError | None
    status_code: int | None
    headers: Mapping[str, str]

    def __post_init__(self) -> None:
        if self.ok == (self.error is not None):
            raise ValueError("an API result must contain exactly one outcome")
        object.__setattr__(
            self,
            "headers",
            MappingProxyType({str(key).lower(): str(value) for key, value in self.headers.items()}),
        )


class ApiClient:
    """Versioned API conveniences plus generic reads for page contracts."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        opener: OpenUrl | Any | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        api_key: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("PUMPFUN_API_URL", DEFAULT_API_URL)).rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("API URL must use http or https")
        self.timeout_seconds = _bounded_timeout(timeout_seconds)
        self.api_key = api_key or os.getenv("PUMPFUN_API_KEY")
        self.workspace_id = workspace_id or os.getenv("PUMPFUN_WORKSPACE_ID")
        if opener is None:
            self._open: OpenUrl = urlopen
        elif callable(opener):
            self._open = opener
        elif callable(getattr(opener, "open", None)):
            self._open = opener.open
        else:
            raise TypeError("opener must be callable or expose open()")

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> ApiResult[Any]:
        """GET a JSON route and preserve transport failures as explicit values."""

        return self._request(
            "GET",
            path,
            params=params,
            timeout_seconds=timeout_seconds,
        )

    def post(
        self,
        path: str,
        payload: Any,
        *,
        params: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> ApiResult[Any]:
        """POST a JSON document and decode the JSON response."""

        encoded = json.dumps(
            payload,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return self._request(
            "POST",
            path,
            params=params,
            body=encoded,
            timeout_seconds=timeout_seconds,
        )

    def experiment_capabilities(self) -> ApiResult[Any]:
        return self.get("/api/v1/experiment-capabilities")

    def validate_experiment_spec(self, spec: Mapping[str, Any]) -> ApiResult[Any]:
        return self.post("/api/v1/experiment-specs/validate", spec)

    def create_training_run(
        self,
        client_request_id: Any,
        spec: Mapping[str, Any],
    ) -> ApiResult[Any]:
        """Submit a durable request using a caller-owned idempotency key."""

        payload = {"client_request_id": str(client_request_id), "spec": dict(spec)}
        return self.post("/api/v1/training-runs", payload)

    def list_training_runs(
        self,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApiResult[Any]:
        return self.get(
            "/api/v1/training-runs",
            params={"status": status, "limit": limit, "offset": offset},
        )

    def get_training_run(self, run_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/training-runs/{_segment(run_id)}")

    def cancel_training_run(self, run_id: Any, reason: str | None = None) -> ApiResult[Any]:
        payload = {"reason": reason} if reason is not None else {}
        return self.post(f"/api/v1/training-runs/{_segment(run_id)}/cancel", payload)

    def get_training_dataset(self, run_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/training-runs/{_segment(run_id)}/dataset")

    def list_model_artifacts(
        self,
        training_run_id: Any | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApiResult[Any]:
        return self.get(
            "/api/v1/model-artifacts",
            params={
                "training_run_id": training_run_id,
                "limit": limit,
                "offset": offset,
            },
        )

    def get_model_artifact(self, artifact_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/model-artifacts/{_segment(artifact_id)}")

    def get_training_run_artifact(self, run_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/training-runs/{_segment(run_id)}/model-artifact")

    def list_artifact_evaluations(self, artifact_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/model-artifacts/{_segment(artifact_id)}/evaluations")

    def list_artifact_predictions(
        self,
        artifact_id: Any,
        partition: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> ApiResult[Any]:
        return self.get(
            f"/api/v1/model-artifacts/{_segment(artifact_id)}/predictions",
            params={"partition": partition, "limit": limit, "offset": offset},
        )

    def get_artifact_diagnostics(self, artifact_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/model-artifacts/{_segment(artifact_id)}/diagnostics")

    def strategy_capabilities(self) -> ApiResult[Any]:
        return self.get("/api/v1/strategy-capabilities")

    def create_strategy(
        self,
        client_request_id: Any,
        spec: Mapping[str, Any],
    ) -> ApiResult[Any]:
        return self.post(
            "/api/v1/strategies",
            {"client_request_id": str(client_request_id), "spec": dict(spec)},
        )

    def list_strategies(self, limit: int = 50, offset: int = 0) -> ApiResult[Any]:
        return self.get(
            "/api/v1/strategies",
            params={"limit": limit, "offset": offset},
        )

    def list_strategy_versions(
        self,
        strategy_id: Any,
        limit: int = 50,
        offset: int = 0,
    ) -> ApiResult[Any]:
        return self.get(
            f"/api/v1/strategies/{_segment(strategy_id)}/versions",
            params={"limit": limit, "offset": offset},
        )

    def create_paper_run(
        self,
        *,
        client_request_id: Any,
        name: str,
        strategy_version_id: Any,
        initial_cash_sol: Any,
    ) -> ApiResult[Any]:
        return self.post(
            "/api/v1/paper-runs",
            {
                "client_request_id": str(client_request_id),
                "name": name,
                "strategy_version_id": str(strategy_version_id),
                "initial_cash_sol": str(initial_cash_sol),
            },
        )

    def list_paper_runs(self, limit: int = 50, offset: int = 0) -> ApiResult[Any]:
        return self.get(
            "/api/v1/paper-runs",
            params={"limit": limit, "offset": offset},
        )

    def get_paper_run(self, paper_run_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/paper-runs/{_segment(paper_run_id)}")

    def command_paper_run(
        self,
        paper_run_id: Any,
        command: Literal["activate", "pause", "resume", "stop"],
        message: str | None = None,
    ) -> ApiResult[Any]:
        payload = {"message": message} if message else {}
        return self.post(
            f"/api/v1/paper-runs/{_segment(paper_run_id)}/{command}",
            payload,
        )

    def list_paper_decisions(
        self,
        paper_run_id: Any,
        limit: int = 100,
        offset: int = 0,
    ) -> ApiResult[Any]:
        return self.get(
            f"/api/v1/paper-runs/{_segment(paper_run_id)}/decisions",
            params={"limit": limit, "offset": offset},
        )

    def get_paper_outcomes(self, paper_run_id: Any) -> ApiResult[Any]:
        return self.get(f"/api/v1/paper-runs/{_segment(paper_run_id)}/outcomes")

    def get_paper_decision(self, paper_run_id: Any, decision_id: Any) -> ApiResult[Any]:
        return self.get(
            f"/api/v1/paper-runs/{_segment(paper_run_id)}/decisions/{_segment(decision_id)}"
        )

    def compare_paper_runs(self, paper_run_ids: list[Any]) -> ApiResult[Any]:
        return self.get(
            "/api/v1/paper-run-comparisons",
            params={"paper_run_id": [str(run_id) for run_id in paper_run_ids]},
        )

    def _request(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        params: Mapping[str, Any] | None,
        body: bytes | None = None,
        timeout_seconds: float | None,
    ) -> ApiResult[Any]:
        timeout = (
            self.timeout_seconds if timeout_seconds is None else _bounded_timeout(timeout_seconds)
        )
        url = _url(self.base_url, path, params)
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        if self.workspace_id:
            headers["X-Workspace-ID"] = self.workspace_id
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=body, headers=headers, method=method)

        try:
            response = self._open(request, timeout=timeout)
        except HTTPError as exc:
            return _http_failure(exc)
        except (URLError, TimeoutError, OSError) as exc:
            return _network_failure(exc)

        try:
            status = getattr(response, "status", None)
            status_code = int(status if status is not None else response.getcode())
            response_headers = _headers(response.headers)
            raw = response.read()
        except (URLError, TimeoutError, OSError) as exc:
            return _network_failure(exc)
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

        if not 200 <= status_code < 300:
            return _http_payload_failure(status_code, raw, response_headers)
        try:
            data = _decode_json(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            error = ApiError(
                message="The backend returned an invalid JSON response.",
                detail=None,
                status_code=status_code,
                kind="invalid_json",
                retryable=False,
            )
            return ApiResult(False, None, error, status_code, response_headers)
        return ApiResult(True, data, None, status_code, response_headers)


def _bounded_timeout(value: float) -> float:
    timeout = float(value)
    if not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"timeout must be between {MIN_TIMEOUT_SECONDS:g} and {MAX_TIMEOUT_SECONDS:g} seconds"
        )
    return timeout


def _segment(value: Any) -> str:
    return quote(str(value), safe="")


def _url(base_url: str, path: str, params: Mapping[str, Any] | None) -> str:
    if "://" in path:
        raise ValueError("API paths must be relative")
    normalized_path = path if path.startswith("/") else f"/{path}"
    values = {
        key: _query_value(value) for key, value in (params or {}).items() if value is not None
    }
    query = urlencode(values, doseq=True)
    separator = "&" if "?" in normalized_path else "?"
    suffix = f"{separator}{query}" if query else ""
    return f"{base_url}{normalized_path}{suffix}"


def _query_value(value: Any) -> Any:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (list, tuple)):
        return [_query_value(item) for item in value]
    return str(value)


def _decode_json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"))


def _headers(headers: Any) -> Mapping[str, str]:
    if headers is None:
        return {}
    items = headers.items() if callable(getattr(headers, "items", None)) else []
    return {str(key).lower(): str(value) for key, value in items}


def _http_failure(exc: HTTPError) -> ApiResult[Any]:
    response_headers = _headers(exc.headers)
    try:
        raw = exc.read()
    finally:
        exc.close()
    return _http_payload_failure(exc.code, raw, response_headers)


def _http_payload_failure(
    status_code: int,
    raw: bytes,
    response_headers: Mapping[str, str],
) -> ApiResult[Any]:
    try:
        payload = _decode_json(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        text = raw.decode("utf-8", errors="replace").strip()
        payload = text or None
    detail = payload.get("detail", payload) if isinstance(payload, Mapping) else payload
    error = ApiError(
        message=_detail_message(detail, fallback=f"HTTP {status_code}"),
        detail=detail,
        status_code=status_code,
        kind="http",
        retryable=status_code in _RETRYABLE_HTTP_STATUSES,
    )
    return ApiResult(False, None, error, status_code, response_headers)


def _network_failure(exc: Exception) -> ApiResult[Any]:
    reason = getattr(exc, "reason", exc)
    message = str(reason).strip() or type(reason).__name__
    error = ApiError(
        message=f"The backend could not be reached: {message}",
        detail=None,
        status_code=None,
        kind="network",
        retryable=True,
    )
    return ApiResult(False, None, error, None, {})


def _detail_message(detail: Any, *, fallback: str) -> str:
    if isinstance(detail, str) and detail:
        return detail
    if isinstance(detail, Mapping):
        message = detail.get("message")
        if isinstance(message, str) and message:
            return message
        issues = detail.get("issues")
        if isinstance(issues, list) and issues:
            return _issue_message(issues[0])
        code = detail.get("code")
        if isinstance(code, str) and code:
            return code.replace("_", " ").capitalize()
    if isinstance(detail, list) and detail:
        return _issue_message(detail[0])
    return fallback


def _issue_message(issue: Any) -> str:
    if not isinstance(issue, Mapping):
        return str(issue)
    message = issue.get("message") or issue.get("msg") or issue.get("code")
    location = issue.get("field") or issue.get("loc")
    if isinstance(location, (list, tuple)):
        location = ".".join(str(item) for item in location if item != "body")
    return f"{location}: {message}" if location and message else str(message or issue)


__all__ = ["ApiClient", "ApiError", "ApiResult"]
