"""Live normalized-event stream over WebSocket, backed by Redis pub/sub."""

import asyncio
from contextlib import suppress
from typing import Annotated, Any, Optional
from uuid import UUID

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect, status

from pumpfun_intelligence.auth.dependencies import PrincipalDependency
from pumpfun_intelligence.auth.service import (
    AuthenticationError,
    AuthenticationService,
    AuthorizationError,
)
from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.streaming.messages import (
    LIVE_EVENT_SCHEMA,
    STREAMABLE_EVENT_TYPES,
    StreamFilter,
)

router = APIRouter(prefix="/api/v1/stream", tags=["stream"])

# RFC 6455 application close codes used by this endpoint.
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_STREAM_DISABLED = 4503


@router.get("/status")
async def stream_status(request: Request, principal: PrincipalDependency) -> dict[str, Any]:
    """Report live-stream fan-out health for this API process."""

    hub = getattr(request.app.state, "live_hub", None)
    if hub is None:
        return {"schema_version": "live_stream_status_v1", "enabled": False}
    return {"schema_version": "live_stream_status_v1", **hub.snapshot()}


async def _authenticate(websocket: WebSocket) -> Optional[int]:
    """Return a close code when the handshake must be refused, else ``None``."""

    settings = getattr(websocket.app.state, "settings", None) or get_settings()
    # Browsers cannot set WebSocket headers, so the key may also be a query parameter.
    api_key = websocket.headers.get("x-api-key") or websocket.query_params.get("api_key")
    raw_workspace = websocket.headers.get("x-workspace-id") or websocket.query_params.get(
        "workspace_id"
    )
    try:
        workspace_id = UUID(raw_workspace) if raw_workspace else None
        async with websocket.app.state.database.sessions() as session:
            await AuthenticationService(session).authenticate(
                api_key=api_key,
                requested_workspace_id=workspace_id,
                auth_required=settings.auth_required,
            )
    except (AuthenticationError, ValueError):
        return CLOSE_UNAUTHENTICATED
    except AuthorizationError:
        return CLOSE_FORBIDDEN
    return None


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    # Client frames are ignored; this only observes the close handshake.
    with suppress(WebSocketDisconnect):
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass


@router.websocket("/events")
async def stream_events(
    websocket: WebSocket,
    event_type: Annotated[Optional[list[str]], Query()] = None,
    mint: Annotated[Optional[str], Query(min_length=1, max_length=64)] = None,
) -> None:
    """Push normalized events as they are committed, optionally filtered.

    The stream is best effort: it carries no replay or delivery guarantee.
    Clients that need completeness page the PostgreSQL-backed market API.
    """

    await websocket.accept()
    refusal = await _authenticate(websocket)
    if refusal is not None:
        await websocket.close(code=refusal, reason="authentication failed")
        return
    requested = frozenset(event_type) if event_type else None
    if requested is not None and not requested <= STREAMABLE_EVENT_TYPES:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="unsupported event_type",
        )
        return
    hub = getattr(websocket.app.state, "live_hub", None)
    if hub is None:
        await websocket.close(code=CLOSE_STREAM_DISABLED, reason="live stream is not configured")
        return

    stream_filter = StreamFilter(event_types=requested, mint=mint)
    with hub.subscribe(stream_filter) as subscription:
        await websocket.send_json(
            {
                "type": "subscribed",
                "schema_version": LIVE_EVENT_SCHEMA,
                "filter": stream_filter.describe(),
            }
        )
        disconnected = asyncio.create_task(_wait_for_disconnect(websocket))
        try:
            while True:
                next_message = asyncio.create_task(subscription.queue.get())
                done, _ = await asyncio.wait(
                    {next_message, disconnected},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if disconnected in done:
                    next_message.cancel()
                    break
                await websocket.send_text(next_message.result())
        except (WebSocketDisconnect, RuntimeError):
            # The peer vanished between the readiness check and the send.
            pass
        finally:
            disconnected.cancel()
            with suppress(asyncio.CancelledError):
                await disconnected
