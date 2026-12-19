"""Database URL handling, engine construction and the readiness probe.

No PostgreSQL server is needed. Creating an engine does not connect; the
probe test points at a closed local port and expects a clean failure.
"""

import pytest
from pydantic import SecretStr
from sqlalchemy.pool import AsyncAdaptedQueuePool

from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import DatabaseConfigurationError, DatabaseUnavailableError
from delever_visitors.core.settings import Settings
from delever_visitors.infrastructure.database.engine import ASYNC_DRIVER, Database, build_async_url

SECRET = "top-secret-pw"


@pytest.mark.parametrize(
    "raw",
    [
        f"postgresql://delever:{SECRET}@localhost:5432/delever_visitors",
        f"postgresql+psycopg://delever:{SECRET}@localhost:5432/delever_visitors",
    ],
)
def test_postgres_urls_use_psycopg_driver(raw: str) -> None:
    url = build_async_url(raw)

    assert url.drivername == ASYNC_DRIVER
    assert url.database == "delever_visitors"
    assert url.password == SECRET
    assert SECRET not in str(url)


def test_secret_str_is_accepted() -> None:
    url = build_async_url(SecretStr(f"postgresql://u:{SECRET}@db.local/app"))

    assert url.host == "db.local"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (f"postgresql+asyncpg://u:{SECRET}@localhost/db", "Unsupported database driver"),
        (f"postgresql+psycopg2://u:{SECRET}@localhost/db", "Unsupported database driver"),
        (f"mysql://u:{SECRET}@localhost/db", "Unsupported database driver"),
        (f"postgresql://u:{SECRET}@localhost", "must name a database"),
        (f"not a url {SECRET}", "could not be parsed"),
    ],
)
def test_bad_urls_fail_without_echoing_secrets(raw: str, message: str) -> None:
    with pytest.raises(DatabaseConfigurationError, match=message) as excinfo:
        build_async_url(raw)

    assert SECRET not in str(excinfo.value)
    assert excinfo.value.__cause__ is None


def test_missing_database_url_has_a_clear_error() -> None:
    with pytest.raises(DatabaseConfigurationError, match="DELEVER_VISITORS_DATABASE_URL"):
        Database.from_settings(Settings())


def test_engine_creation_does_not_connect() -> None:
    # Port 1 on localhost is closed; creating the engine must still succeed.
    database = Database.create("postgresql://u:pw@127.0.0.1:1/never_used_test", connect_timeout_s=2)
    try:
        assert database.engine.url.database == "never_used_test"
        assert database.engine.url.drivername == ASYNC_DRIVER
    finally:
        run_async(database.dispose())


def test_engine_uses_pool_settings() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql://u:pw@127.0.0.1:1/never_used_test"),
        database_pool_size=3,
        database_max_overflow=1,
    )

    database = Database.from_settings(settings)
    try:
        pool = database.engine.pool
        assert isinstance(pool, AsyncAdaptedQueuePool)
        assert pool.size() == 3
    finally:
        run_async(database.dispose())


def test_probe_reports_unreachable_database() -> None:
    async def probe() -> None:
        async with Database.create(
            "postgresql://u:pw@127.0.0.1:1/never_used_test", connect_timeout_s=2
        ) as database:
            await database.ping()

    with pytest.raises(DatabaseUnavailableError, match="not reachable"):
        run_async(probe())
