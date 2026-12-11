from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import event
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

# aiosqlite logs every statement with its bound values at DEBUG; pin it to
# WARNING so turning on debug logging never writes a search query or a secret
# to the log (docs/designs/forge-front-door.md, M1 logging).
logging.getLogger("aiosqlite").setLevel(logging.WARNING)


def _set_sqlite_pragmas(dbapi_connection, _) -> None:
    cursor = dbapi_connection.cursor()
    # WAL: readers don't block writers, matching Forge's single-writer,
    # occasional-concurrent-reader access pattern better than the default
    # rollback journal. Foreign keys: SQLite ignores FK constraints unless
    # explicitly enabled per-connection.
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


# hide_parameters: a SQLAlchemy error message otherwise carries the bound
# values (`[parameters: ('%<query>%',)]`), and the 500 handler logs it, which
# would put a search query or a secret into the server log.
@lru_cache
def get_engine() -> AsyncEngine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(settings.database_url, echo=False, hide_parameters=True)
    event.listen(engine.sync_engine, "connect", _set_sqlite_pragmas)
    return engine


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


def create_background_sessionmaker() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Sessions for a long-running background task (the agent grant sweeper).

    Its own engine with no pool: each session opens a fresh connection and
    closes it, so the task never shares pooled connections with request
    handlers or with another event loop (tests drive the app from a second
    loop). The caller disposes the engine on shutdown.
    """
    engine = create_async_engine(get_settings().database_url, echo=False, hide_parameters=True, poolclass=NullPool)
    event.listen(engine.sync_engine, "connect", _set_sqlite_pragmas)
    return engine, async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
