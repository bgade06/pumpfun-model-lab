"""Stateless FastAPI composition root; jobs and ingestion run separately."""

import asyncio
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI

from pumpfun_intelligence.api.analytics_routes import router as analytics_router
from pumpfun_intelligence.api.auth_routes import router as auth_router
from pumpfun_intelligence.api.dataset_routes import router as dataset_router
from pumpfun_intelligence.api.experiment_routes import router as experiment_router
from pumpfun_intelligence.api.health_routes import router as health_router
from pumpfun_intelligence.api.market_routes import router as market_router
from pumpfun_intelligence.api.model_artifact_routes import router as model_artifact_router
from pumpfun_intelligence.api.operations_routes import router as operations_router
from pumpfun_intelligence.api.paper_run_routes import router as paper_run_router
from pumpfun_intelligence.api.strategy_routes import router as strategy_router
from pumpfun_intelligence.api.stream_routes import router as stream_router
from pumpfun_intelligence.api.training_run_routes import router as training_run_router
from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.logging import configure_logging
from pumpfun_intelligence.operations.heartbeat import run_heartbeat
from pumpfun_intelligence.operations.identity import service_instance_id
from pumpfun_intelligence.operations.metrics import HttpMetrics
from pumpfun_intelligence.operations.middleware import RequestContextMiddleware
from pumpfun_intelligence.streaming.hub import create_hub

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    database = Database(settings)
    app.state.settings = settings
    app.state.database = database
    hub = create_hub(settings)
    app.state.live_hub = hub
    tasks = [
        asyncio.create_task(
            run_heartbeat(
                database,
                role="api",
                instance_id=service_instance_id("api"),
                interval_seconds=min(settings.heartbeat_interval_seconds, 20),
                details=lambda: {"live_stream": hub.snapshot() if hub else {"enabled": False}},
            ),
            name="api-heartbeat",
        )
    ]
    if hub is not None:
        tasks.append(asyncio.create_task(hub.run(), name="live-event-hub"))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        if hub is not None:
            with suppress(Exception):
                await hub.close()
        await database.close()


app = FastAPI(
    title="Pump.fun Intelligence API",
    version="0.1.0",
    description="Explainable, paper-trading-first Solana token intelligence.",
    lifespan=lifespan,
)
http_metrics = HttpMetrics()
app.state.metrics = http_metrics
app.add_middleware(RequestContextMiddleware, metrics=http_metrics)
app.include_router(health_router)
app.include_router(market_router)
app.include_router(experiment_router)
app.include_router(training_run_router)
app.include_router(dataset_router)
app.include_router(model_artifact_router)
app.include_router(strategy_router)
app.include_router(paper_run_router)
app.include_router(analytics_router)
app.include_router(auth_router)
app.include_router(operations_router)
app.include_router(stream_router)


def run() -> None:
    uvicorn.run(
        "pumpfun_intelligence.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )
