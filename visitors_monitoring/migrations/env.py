"""Alembic environment for the visitors_monitoring PostgreSQL schema.

* Metadata: `delever_visitors.infrastructure.database.models.Base.metadata`.
* URL: `Config.attributes["database_url"]` when set programmatically (tests),
  otherwise `DELEVER_VISITORS_DATABASE_URL` from the environment or `.env`
  via the application settings. Nothing is hardcoded and the URL is never
  logged.
* Online migrations use the async psycopg 3 engine (`run_sync` bridge) on a
  psycopg-compatible event loop, also on Windows.
* Offline mode (`alembic upgrade head --sql`) needs no database URL.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import URL, Connection
from sqlalchemy.ext.asyncio import create_async_engine

from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import DatabaseConfigurationError
from delever_visitors.core.settings import ENV_PREFIX, default_env_file, load_settings
from delever_visitors.infrastructure.database.engine import build_async_url
from delever_visitors.infrastructure.database.models import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> URL:
    override = config.attributes.get("database_url")
    if override is not None:
        return build_async_url(override)
    settings = load_settings(env_file=default_env_file())
    if settings.database_url is None:
        raise DatabaseConfigurationError(
            f"The database is not configured: set {ENV_PREFIX}DATABASE_URL (see .env.example)"
        )
    return build_async_url(settings.database_url)


def run_migrations_offline() -> None:
    context.configure(
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    run_async(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
