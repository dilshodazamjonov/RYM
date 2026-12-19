"""Async engine, session factory and connectivity probe.

`Database` owns one `AsyncEngine` (connection pool) and an `async_sessionmaker`.
Create it from an entry point (API lifespan, CLI, Alembic, tests), never at
import time, and dispose of it on shutdown (or use it as an async context
manager).

Sessions
--------
`Database.session()` yields a fresh `AsyncSession` for one unit of work, such
as one HTTP request. A session must never be shared between concurrently
running tasks. Transactions are opened explicitly by application services
(`async with session.begin(): ...`): the block commits on success and rolls
back on any exception. Closing a session rolls back anything uncommitted.

Secrets
-------
URLs are handled as `sqlalchemy.engine.URL` objects, whose `str()` masks the
password, and `hide_parameters=True` keeps bound values out of SQLAlchemy
error messages. Configuration errors never echo the URL.

Windows
-------
psycopg's async mode needs a selector event loop on Windows. Use
`core.async_runner.run_async` (CLI, Alembic) or `python -m
delever_visitors.api`, which both select it.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Final, Self

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from delever_visitors.core.errors import DatabaseConfigurationError, DatabaseUnavailableError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.core.settings import ENV_PREFIX, Settings

ASYNC_DRIVER: Final = "postgresql+psycopg"
_ACCEPTED_DRIVERS: Final = frozenset({"postgresql", ASYNC_DRIVER})

_logger = get_logger(__name__)


def build_async_url(raw_url: str | SecretStr) -> URL:
    """Parse a PostgreSQL URL and select the psycopg 3 driver.

    `postgresql://` becomes `postgresql+psycopg://`. Other drivers (psycopg2,
    asyncpg) are rejected because they are not installed. Errors never contain
    the URL.
    """
    value = raw_url.get_secret_value() if isinstance(raw_url, SecretStr) else raw_url
    try:
        url = make_url(value)
    except ArgumentError:
        raise DatabaseConfigurationError("The database URL could not be parsed") from None

    if url.drivername not in _ACCEPTED_DRIVERS:
        raise DatabaseConfigurationError(
            f"Unsupported database driver {url.drivername!r}; "
            f"use postgresql:// or {ASYNC_DRIVER}://"
        )
    if not url.database:
        raise DatabaseConfigurationError("The database URL must name a database")
    return url.set(drivername=ASYNC_DRIVER)


class Database:
    """Engine and session factory for one process."""

    def __init__(self, engine: AsyncEngine, *, probe_timeout_s: float) -> None:
        self._engine = engine
        self._probe_timeout_s = probe_timeout_s
        # expire_on_commit=False: objects stay readable after commit without
        # implicit (synchronous) reloads, which async sessions cannot do.
        self._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @classmethod
    def create(
        cls,
        url: str | SecretStr,
        *,
        pool_size: int = 5,
        max_overflow: int = 5,
        connect_timeout_s: int = 5,
    ) -> Self:
        """Build the engine. No connection is opened until first use."""
        engine = create_async_engine(
            build_async_url(url),
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=connect_timeout_s * 2,
            # Replace connections dropped by the server (restart, idle timeout).
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"connect_timeout": connect_timeout_s},
        )
        return cls(engine, probe_timeout_s=float(connect_timeout_s) + 1.0)

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        if settings.database_url is None:
            raise DatabaseConfigurationError(
                f"The database is not configured: set {ENV_PREFIX}DATABASE_URL (see .env.example)"
            )
        return cls.create(
            settings.database_url,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            connect_timeout_s=settings.database_connect_timeout_s,
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """A new session for one unit of work; closed (and rolled back) on exit."""
        async with self._session_factory() as session:
            yield session

    async def ping(self) -> None:
        """Run `SELECT 1`; raise `DatabaseUnavailableError` if that fails or times out."""
        try:
            async with asyncio.timeout(self._probe_timeout_s), self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            # Only the exception type is logged: driver messages can name hosts and users.
            _logger.warning("Database probe failed: %s", type(exc).__name__)
            raise DatabaseUnavailableError("The database is not reachable") from exc

    async def dispose(self) -> None:
        """Close every pooled connection. Safe to call more than once."""
        await self._engine.dispose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.dispose()
