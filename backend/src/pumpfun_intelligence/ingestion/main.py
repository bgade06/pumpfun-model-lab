"""Singleton ingestion and causal-maintenance process entrypoint."""

import asyncio
import logging
from contextlib import suppress

from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.feature_engine import (
    generate_due_feature_rows,
    run_feature_scheduler,
)
from pumpfun_intelligence.ingestion.graduated_prices import run_graduated_price_scheduler
from pumpfun_intelligence.ingestion.health import FeedHealth
from pumpfun_intelligence.ingestion.pumpportal import PumpPortalIngestor
from pumpfun_intelligence.ingestion.solana_rpc import SelectiveTradeIngestor
from pumpfun_intelligence.labeling import finalize_due_outcomes, run_outcome_scheduler
from pumpfun_intelligence.logging import configure_logging
from pumpfun_intelligence.operations.heartbeat import run_heartbeat
from pumpfun_intelligence.operations.identity import service_instance_id
from pumpfun_intelligence.operations.leadership import singleton_role
from pumpfun_intelligence.streaming.publisher import create_publisher

logger = logging.getLogger(__name__)


async def run_ingestion() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings)
    instance_id = service_instance_id("ingestion")
    try:
        while True:
            async with singleton_role(database, "ingestion") as leadership:
                if not leadership.acquired:
                    logger.info("ingestion leadership held by another replica")
                    await asyncio.sleep(5)
                    continue
                logger.info("ingestion leadership acquired", extra={"instance_id": instance_id})
                await _run_leader(database, settings, instance_id, leadership)
    finally:
        await database.close()


async def _run_leader(database, settings, instance_id, leadership) -> None:
    pump_health = FeedHealth()
    rpc_health = FeedHealth()
    publisher = create_publisher(settings)
    ingestor = PumpPortalIngestor(settings, database, pump_health, publisher=publisher)
    rpc_ingestor = SelectiveTradeIngestor(settings, database, rpc_health, publisher=publisher)
    horizon = settings.graduation_label_horizon_seconds
    async with database.sessions() as session:
        await finalize_due_outcomes(session, horizon_seconds=horizon)
    async with database.sessions() as session:
        await generate_due_feature_rows(session, generation_mode="historical_backfill")

    tasks = [
        asyncio.create_task(run_feature_scheduler(database), name="feature-scheduler"),
        asyncio.create_task(
            run_outcome_scheduler(database, horizon_seconds=horizon),
            name="outcome-scheduler",
        ),
        asyncio.create_task(
            run_heartbeat(
                database,
                role="ingestion",
                instance_id=instance_id,
                interval_seconds=min(settings.heartbeat_interval_seconds, 20),
                details=lambda: {
                    "leader": True,
                    "pumpportal": pump_health.snapshot(),
                    "solana_rpc": rpc_health.snapshot(),
                    "live_stream": publisher.snapshot() if publisher else {"enabled": False},
                },
            ),
            name="ingestion-heartbeat",
        ),
    ]
    if publisher is not None:
        tasks.append(asyncio.create_task(publisher.run(), name="live-event-publisher"))
    if settings.graduated_price_poll_enabled:
        tasks.append(
            asyncio.create_task(
                run_graduated_price_scheduler(database, settings),
                name="graduated-price-scheduler",
            )
        )
    if settings.ingestion_enabled:
        tasks.append(asyncio.create_task(ingestor.run(), name="pumpportal-ingestion"))
    if settings.rpc_trade_ingestion_enabled:
        tasks.append(asyncio.create_task(rpc_ingestor.run(), name="solana-rpc-ingestion"))
    try:
        while True:
            await asyncio.sleep(10)
            await leadership.check()
            for task in tasks:
                if task.done():
                    task.result()
    finally:
        await ingestor.stop()
        await rpc_ingestor.stop()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        if publisher is not None:
            with suppress(Exception):
                await publisher.close()


def run() -> None:
    asyncio.run(run_ingestion())
