import asyncio
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI

from pumpfun_intelligence.api.routes import router
from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.feature_engine import generate_due_feature_rows, run_feature_scheduler
from pumpfun_intelligence.ingestion.graduated_prices import run_graduated_price_scheduler
from pumpfun_intelligence.ingestion.health import FeedHealth
from pumpfun_intelligence.ingestion.lineage import run_lineage_scheduler
from pumpfun_intelligence.ingestion.pumpportal import PumpPortalIngestor
from pumpfun_intelligence.ingestion.solana_rpc import SelectiveTradeIngestor
from pumpfun_intelligence.labeling import finalize_due_outcomes, run_outcome_scheduler
from pumpfun_intelligence.logging import configure_logging
from pumpfun_intelligence.maintenance import run_maintenance_scheduler
from pumpfun_intelligence.modeling import run_model_eval_scheduler
from pumpfun_intelligence.paper_runtime import run_paper_trading_scheduler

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
    app.state.feature_task = None
    app.state.outcome_task = None
    app.state.model_eval_task = None
    app.state.paper_task = None
    app.state.maintenance_task = None
    app.state.graduated_price_task = None
    app.state.lineage_task = None
    app.state.rpc_ingestor = None
    app.state.rpc_ingestion_task = None
    app.state.rpc_feed_health = FeedHealth()

    horizon = settings.graduation_label_horizon_seconds
    # Schema is managed by Alembic; run `alembic upgrade head` before starting.
    async with database.sessions() as session:
        await finalize_due_outcomes(session, horizon_seconds=horizon)
    async with database.sessions() as session:
        await generate_due_feature_rows(session, generation_mode="historical_backfill")
    app.state.feature_task = asyncio.create_task(
        run_feature_scheduler(database), name="feature-scheduler"
    )
    app.state.outcome_task = asyncio.create_task(
        run_outcome_scheduler(database, horizon_seconds=horizon), name="outcome-scheduler"
    )
    app.state.model_eval_task = asyncio.create_task(
        run_model_eval_scheduler(database), name="model-eval-scheduler"
    )
    app.state.paper_task = asyncio.create_task(
        run_paper_trading_scheduler(database, settings=settings), name="paper-trading-scheduler"
    )
    app.state.maintenance_task = asyncio.create_task(
        run_maintenance_scheduler(database, settings.trade_event_retention_days),
        name="maintenance-scheduler",
    )
    if settings.graduated_price_poll_enabled:
        app.state.graduated_price_task = asyncio.create_task(
            run_graduated_price_scheduler(database, settings),
            name="graduated-price-scheduler",
        )
    if settings.lineage_enabled:
        app.state.lineage_task = asyncio.create_task(
            run_lineage_scheduler(database, settings), name="lineage-scheduler"
        )
    if settings.ingestion_enabled:
        ingestor = PumpPortalIngestor(settings, database, health)
        app.state.ingestor = ingestor
        app.state.ingestion_task = asyncio.create_task(ingestor.run(), name="pumpportal-ingestion")
    if settings.rpc_trade_ingestion_enabled:
        rpc_ingestor = SelectiveTradeIngestor(settings, database, app.state.rpc_feed_health)
        app.state.rpc_ingestor = rpc_ingestor
        app.state.rpc_ingestion_task = asyncio.create_task(
            rpc_ingestor.run(), name="solana-rpc-trade-ingestion"
        )

    try:
        yield
    finally:
        if app.state.ingestor:
            await app.state.ingestor.stop()
        if app.state.ingestion_task:
            app.state.ingestion_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.ingestion_task
        if app.state.rpc_ingestor:
            await app.state.rpc_ingestor.stop()
        if app.state.rpc_ingestion_task:
            app.state.rpc_ingestion_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.rpc_ingestion_task
        if app.state.feature_task:
            app.state.feature_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.feature_task
        if app.state.outcome_task:
            app.state.outcome_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.outcome_task
        if app.state.model_eval_task:
            app.state.model_eval_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.model_eval_task
        if app.state.paper_task:
            app.state.paper_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.paper_task
        if app.state.maintenance_task:
            app.state.maintenance_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.maintenance_task
        if app.state.graduated_price_task:
            app.state.graduated_price_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.graduated_price_task
        if app.state.lineage_task:
            app.state.lineage_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.lineage_task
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
