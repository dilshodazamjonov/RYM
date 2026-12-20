"""FastAPI dependency providers.

Resources live on `app.state` (set by `create_app` and its lifespan); nothing
here is a module-level global. Each request that needs the database gets its
own `AsyncSession`, closed when the request finishes. Services open and commit
their own transactions, so a response is only produced after its commit.

Tests replace `get_run_service`, `get_ingestion_service`,
`get_event_query_service`, `get_analytics_service` or `get_optional_database` through
`app.dependency_overrides` to run without PostgreSQL.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.analytics import AnalyticsService
from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.event_queries import EventQueryService
from delever_visitors.application.replay import ReplayService
from delever_visitors.application.runs import RunService
from delever_visitors.application.visitor_analytics import VisitorAnalyticsService
from delever_visitors.core.errors import DatabaseConfigurationError
from delever_visitors.core.settings import ENV_PREFIX, Settings
from delever_visitors.infrastructure.database.engine import Database


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_optional_database(request: Request) -> Database | None:
    """The process-wide `Database`, or None when no DATABASE_URL is configured."""
    database: Database | None = request.app.state.database
    return database


def get_database(
    database: Annotated[Database | None, Depends(get_optional_database)],
) -> Database:
    if database is None:
        raise DatabaseConfigurationError(
            f"The database is not configured: set {ENV_PREFIX}DATABASE_URL"
        )
    return database


async def get_session(
    database: Annotated[Database, Depends(get_database)],
) -> AsyncIterator[AsyncSession]:
    async with database.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_run_service(session: SessionDep) -> RunService:
    return RunService(session)


def get_ingestion_service(session: SessionDep) -> EventIngestionService:
    return EventIngestionService(session)


def get_event_query_service(session: SessionDep) -> EventQueryService:
    return EventQueryService(session)


def get_analytics_service(session: SessionDep) -> AnalyticsService:
    return AnalyticsService(session)


def get_replay_service(session: SessionDep, request: Request) -> ReplayService:
    settings = get_settings(request)
    return ReplayService(
        session,
        verification_grace_ms=settings.cleaning_verification_grace_ms,
        camera_verification=settings.enable_camera_verification,
    )


def get_visitor_analytics_service(session: SessionDep) -> VisitorAnalyticsService:
    return VisitorAnalyticsService(session)


OptionalDatabaseDep = Annotated[Database | None, Depends(get_optional_database)]
RunServiceDep = Annotated[RunService, Depends(get_run_service)]
IngestionServiceDep = Annotated[EventIngestionService, Depends(get_ingestion_service)]
EventQueryServiceDep = Annotated[EventQueryService, Depends(get_event_query_service)]
AnalyticsServiceDep = Annotated[AnalyticsService, Depends(get_analytics_service)]
ReplayServiceDep = Annotated[ReplayService, Depends(get_replay_service)]
VisitorAnalyticsServiceDep = Annotated[
    VisitorAnalyticsService, Depends(get_visitor_analytics_service)
]
