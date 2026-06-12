"""LangGraph Postgres checkpointer lifecycle.

Uses a psycopg AsyncConnectionPool owned by the FastAPI lifespan so connections
are reused across requests and closed cleanly on shutdown.
"""

import logging

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import Settings

logger = logging.getLogger(__name__)


class CheckpointerManager:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: AsyncConnectionPool | None = None
        self.checkpointer: AsyncPostgresSaver | None = None

    async def start(self) -> None:
        self._pool = AsyncConnectionPool(
            conninfo=self._settings.database_url,
            min_size=self._settings.db_pool_min_size,
            max_size=self._settings.db_pool_max_size,
            open=False,
            kwargs={
                # Required by AsyncPostgresSaver:
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
        )
        await self._pool.open()
        self.checkpointer = AsyncPostgresSaver(self._pool)
        # Creates checkpoint tables if they don't exist (idempotent).
        # In strict environments, run this once via a migration instead of at boot.
        await self.checkpointer.setup()
        logger.info("Postgres checkpointer ready (pool max_size=%d)", self._settings.db_pool_max_size)

    async def stop(self) -> None:
        if self._pool:
            await self._pool.close()
            logger.info("Postgres checkpointer pool closed")

    @property
    def ready(self) -> bool:
        return self.checkpointer is not None and self._pool is not None and not self._pool.closed
