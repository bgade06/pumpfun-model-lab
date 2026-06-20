from fastapi import APIRouter, Request, Response, status

router = APIRouter()


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness(request: Request, response: Response) -> dict[str, object]:
    database_ok = await request.app.state.database.ping()
    ingestion_enabled = request.app.state.settings.ingestion_enabled
    feed_ok = request.app.state.feed_health.connected if ingestion_enabled else True
    ready = database_ok and feed_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if ready else "not_ready",
        "database": database_ok,
        "feed": feed_ok,
        "ingestion_enabled": ingestion_enabled,
    }


@router.get("/feed/status")
async def feed_status(request: Request) -> dict[str, object]:
    return request.app.state.feed_health.snapshot()
