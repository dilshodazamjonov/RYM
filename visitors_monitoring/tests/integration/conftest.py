"""PostgreSQL integration test setup.

These tests run only against a dedicated, disposable test database, e.g.

    DELEVER_VISITORS_TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/delever_test

They are skipped when the variable is unset. They refuse to run (fail) when
the database name does not contain "test" or when it is the application
database from DELEVER_VISITORS_DATABASE_URL, because they downgrade the schema
to `base`, migrate it to `head` and TRUNCATE both tables before every test.

Set the variable in the shell, not in `.env`: the application settings reject
unknown keys in `.env`.

Tests are synchronous and run each async scenario on a fresh event loop via
`run_async`, so no pytest asyncio plugin is required and Windows uses the
selector loop psycopg needs.
"""

import contextlib
import os
from pathlib import Path
from typing import Final

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import pool, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import DatabaseConfigurationError
from delever_visitors.core.settings import ENV_PREFIX
from delever_visitors.infrastructure.database.engine import build_async_url
from delever_visitors.infrastructure.database.models import Base

TEST_DATABASE_URL_ENV: Final = f"{ENV_PREFIX}TEST_DATABASE_URL"

# Read at import (collection) time: tests/conftest.py removes every
# DELEVER_VISITORS_* variable before each test runs.
_TEST_URL: Final = os.environ.get(TEST_DATABASE_URL_ENV)
_APP_URL: Final = os.environ.get(f"{ENV_PREFIX}DATABASE_URL")

PROJECT_ROOT: Final = Path(__file__).resolve().parents[2]


def _identity(url: URL) -> tuple[str | None, int | None, str | None]:
    return (url.host, url.port, url.database)


def _checked_test_url(raw: str) -> str:
    try:
        url = build_async_url(raw)
    except DatabaseConfigurationError as exc:
        pytest.fail(f"{TEST_DATABASE_URL_ENV} is invalid: {exc}")
    if "test" not in (url.database or "").lower():
        pytest.fail(
            "Refusing to run destructive integration tests: the database name in "
            f"{TEST_DATABASE_URL_ENV} must contain 'test'."
        )
    if _APP_URL:
        with contextlib.suppress(DatabaseConfigurationError):
            if _identity(build_async_url(_APP_URL)) == _identity(url):
                pytest.fail(
                    f"Refusing to run: {TEST_DATABASE_URL_ENV} is the application database."
                )
    return raw


@pytest.fixture(scope="session")
def test_database_url() -> str:
    if not _TEST_URL:
        pytest.skip(f"{TEST_DATABASE_URL_ENV} is not set; skipping PostgreSQL tests")
    return _checked_test_url(_TEST_URL)


@pytest.fixture(scope="session")
def alembic_config(test_database_url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["database_url"] = test_database_url
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def migrated_database_url(alembic_config: Config, test_database_url: str) -> str:
    """Rebuild the schema from migrations once per session (downgrade, then upgrade)."""
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    return test_database_url


async def _truncate(url: str) -> None:
    engine = create_async_engine(build_async_url(url), poolclass=pool.NullPool)
    try:
        async with engine.begin() as connection:
            # Every table of the current schema (Stage 5B.2 tables reference the runs).
            names = ", ".join(sorted(Base.metadata.tables))
            await connection.execute(text(f"TRUNCATE {names}"))
    finally:
        await engine.dispose()


@pytest.fixture
def database_url(migrated_database_url: str) -> str:
    """A migrated test database whose tables are empty."""
    run_async(_truncate(migrated_database_url))
    return migrated_database_url
