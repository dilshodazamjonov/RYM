"""Liveness and readiness probes."""

from fastapi import APIRouter, Response

from delever_visitors import __version__
from delever_visitors.api.dependencies import OptionalDatabaseDep
from delever_visitors.api.schemas import HealthResponse, ReadinessResponse
from delever_visitors.core.errors import DatabaseUnavailableError

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Liveness")
async def health() -> HealthResponse:
    """The process is up. Needs neither the database nor a GPU."""
    return HealthResponse(version=__version__)


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness",
    responses={503: {"model": ReadinessResponse, "description": "Database unavailable"}},
)
async def ready(database: OptionalDatabaseDep, response: Response) -> ReadinessResponse:
    """The database answers `SELECT 1` within the connect timeout."""
    if database is None:
        response.status_code = 503
        return ReadinessResponse(status="unavailable", database="not_configured")
    try:
        await database.ping()
    except DatabaseUnavailableError:
        response.status_code = 503
        return ReadinessResponse(status="unavailable", database="unreachable")
    return ReadinessResponse(status="ready", database="ok")
