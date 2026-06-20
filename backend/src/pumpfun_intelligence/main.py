import asyncio
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI

from pumpfun_intelligence.api.routes import router
from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.ingestion.health import FeedHealth
from pumpfun_intelligence.ingestion.pumpportal import PumpPortalIngestor
from pumpfun_intelligence.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    database = Database(settings)
    health = FeedHealth()
    app.state.settings = settings
    app.state.database = database
    app.state.feed_health = health
    app.state.ingestor = None
    app.state.ingestion_task = None

    await database.create_schema()
    if settings.ingestion_enabled:
        ingestor = PumpPortalIngestor(settings, database, health)
        app.state.ingestor = ingestor
        app.state.ingestion_task = asyncio.create_task(ingestor.run(), name="pumpportal-ingestion")

    try:
        yield
    finally:
        if app.state.ingestor:
            await app.state.ingestor.stop()
        if app.state.ingestion_task:
            app.state.ingestion_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.ingestion_task
        await database.close()


app = FastAPI(
    title="Pump.fun Intelligence API",
    version="0.1.0",
    description="Explainable, paper-trading-first Solana token intelligence.",
    lifespan=lifespan,
)
app.include_router(router)


def run() -> None:
    uvicorn.run("pumpfun_intelligence.main:app", host="127.0.0.1", port=8000, reload=False)
