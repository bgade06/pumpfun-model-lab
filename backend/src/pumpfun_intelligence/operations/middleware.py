"""Request correlation, access logs, and per-process HTTP metrics."""

import logging
import time
from contextvars import ContextVar
from uuid import uuid4

from pumpfun_intelligence.operations.metrics import HttpMetrics

request_id_context: ContextVar[str] = ContextVar("request_id", default="-")
logger = logging.getLogger("pumpfun_intelligence.http")


class RequestContextMiddleware:
    def __init__(self, app, *, metrics: HttpMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _request_id(scope) or uuid4().hex
        token = request_id_context.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii", errors="ignore")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            duration = time.perf_counter() - started
            route = scope.get("route")
            path = getattr(route, "path", scope.get("path", "unknown"))
            self.metrics.observe(
                method=scope.get("method", "unknown"),
                path=path,
                status_code=status_code,
                duration=duration,
            )
            logger.info(
                "http request completed",
                extra={
                    "event": "http_request",
                    "method": scope.get("method"),
                    "path": path,
                    "status_code": status_code,
                    "duration_seconds": round(duration, 6),
                },
            )
            request_id_context.reset(token)


def _request_id(scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name.lower() == b"x-request-id":
            candidate = value.decode("ascii", errors="ignore").strip()
            return candidate[:128] if candidate else None
    return None
