"""PostgreSQL advisory leadership for singleton ingestion ownership."""

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from pumpfun_intelligence.db.session import Database


def leadership_key(role: str) -> int:
    """Map a role to a stable signed PostgreSQL BIGINT lock key."""

    digest = hashlib.sha256(f"pumpfun-intelligence:{role}".encode()).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


@dataclass(slots=True)
class Leadership:
    connection: AsyncConnection
    key: int
    acquired: bool

    async def check(self) -> None:
        """Raise if the dedicated lock-holding connection has failed."""

        await self.connection.exec_driver_sql("SELECT 1")


@asynccontextmanager
async def singleton_role(database: Database, role: str) -> AsyncIterator[Leadership]:
    """Hold one role lock for the lifetime of a dedicated DB connection."""

    key = leadership_key(role)
    async with database.engine.connect() as connection:
        acquired = bool(
            await connection.scalar(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": key},
            )
        )
        leadership = Leadership(connection=connection, key=key, acquired=acquired)
        try:
            yield leadership
        finally:
            if acquired:
                await connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": key},
                )
