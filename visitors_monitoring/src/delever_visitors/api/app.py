"""FastAPI application factory.

    app = create_app()            # settings from the environment and .env
    app = create_app(settings)    # explicit settings (tests, scripts)

`create_app` configures logging, CORS, error handling and routes. The
database engine is created in the lifespan (not at import or factory time)
and disposed on shutdown. Without `DELEVER_VISITORS_DATABASE_URL` the app
still starts: `/health` works, `/ready` and database endpoints answer 503.
The schema is never created here; run Alembic migrations instead.

Local development only: there is no authentication yet.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from delever_visitors import __version__
from delever_visitors.api.errors import install_exception_handlers
from delever_visitors.api.routes import (
    analytics,
    events,
    health,
    replay,
    runs,
    visitor_analytics,
)
from delever_visitors.core.logging_config import configure_logging, get_logger
from delever_visitors.core.settings import ENV_PREFIX, Settings, default_env_file, load_settings
from delever_visitors.infrastructure.database.engine import Database

_logger = get_logger(__name__)

API_DESCRIPTION = """\
Delever Vision visitor and table operations backend (Stage 2).

* Registers analysis runs (recorded footage or live sessions).
* Ingests normalised operational events atomically and idempotently.
* Returns events in run-timeline order (`ts_ms`, then `event_id`).
* Projects table states, cleaning incidents, visitor counts and time series at
  any recording instant (`as_of_ms`) for synchronized replay (Stage 5B.1).

**Local development only.** Authentication and WebSockets arrive in later
stages. Timestamps are run-timeline milliseconds and do not depend on
playback speed.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings if settings is not None else load_settings(env_file=default_env_file())
    configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database: Database | None = None
        if resolved.database_url is not None:
            # Builds the pool only; the first connection opens on first use.
            database = Database.from_settings(resolved)
        else:
            _logger.warning(
                "%sDATABASE_URL is not set: database endpoints will answer 503", ENV_PREFIX
            )
        app.state.database = database
        try:
            yield
        finally:
            app.state.database = None
            if database is not None:
                await database.dispose()

    app = FastAPI(
        title="Delever Vision - Visitors API",
        version=__version__,
        description=API_DESCRIPTION,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.database = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.cors_allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(runs.router)
    app.include_router(events.router)
    app.include_router(analytics.router)
    if resolved.enable_stage_5b2:
        # Needs migration 0002. Off by default so a 5B.1 database keeps working.
        app.include_router(replay.router)
        app.include_router(visitor_analytics.router)
    return app
