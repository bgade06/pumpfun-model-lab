"""Standalone entrypoint for PostgreSQL-backed training workers."""

import asyncio

from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.logging import configure_logging
from pumpfun_intelligence.operations.heartbeat import run_heartbeat
from pumpfun_intelligence.operations.identity import service_instance_id
from pumpfun_intelligence.workers.paper import PaperWorker
from pumpfun_intelligence.workers.training import TrainingWorker


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings)
    worker_id = service_instance_id("worker")
    training_worker = TrainingWorker(
        database,
        settings,
        worker_id=f"training:{worker_id}",
    )
    paper_worker = PaperWorker(
        database,
        settings,
        worker_id=f"paper:{worker_id}",
    )
    try:
        # The roles share a process for the MVP but retain independent sessions.
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(training_worker.run_forever(), name="training-worker")
            tasks.create_task(paper_worker.run_forever(), name="paper-worker")
            tasks.create_task(
                run_heartbeat(
                    database,
                    role="worker",
                    instance_id=worker_id,
                    interval_seconds=min(settings.heartbeat_interval_seconds, 20),
                    details=lambda: {
                        "training_worker_id": training_worker.worker_id,
                        "paper_worker_id": paper_worker.worker_id,
                    },
                ),
                name="worker-heartbeat",
            )
    finally:
        await database.close()


def run() -> None:
    asyncio.run(run_worker())
