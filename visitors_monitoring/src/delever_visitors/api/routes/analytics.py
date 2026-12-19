"""Replay-aware analytics for one run (Stage 5B.1).

Every endpoint evaluates the run at one recording instant `as_of_ms` (default: the
end of the known timeline) and uses only events with `ts_ms <= as_of_ms`, applied
in `(ts_ms, event_id)` order. Results never depend on playback speed, ingestion
time or the system clock. See docs/analytics.md for field definitions.
"""

from typing import Annotated

from fastapi import APIRouter, Query

from delever_visitors.api.dependencies import AnalyticsServiceDep
from delever_visitors.api.routes import ERROR_RESPONSES, RunIdPath
from delever_visitors.domain.analytics.models import (
    IncidentsAnalytics,
    IncidentStatus,
    RunOverview,
    TablesAnalytics,
    TimeseriesAnalytics,
    VisitorsAnalytics,
)
from delever_visitors.domain.analytics.timeline import ALLOWED_BUCKET_MS, DEFAULT_BUCKET_MS

router = APIRouter(
    prefix="/api/v1/runs/{run_id}/analytics", tags=["analytics"], responses=ERROR_RESPONSES
)

CameraQuery = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=256,
        pattern=r"^\S+$",
        description="Restrict to one camera. Cameras are never merged into one count.",
    ),
]
AsOfQuery = Annotated[
    int | None,
    Query(
        ge=0,
        description=(
            "Recording instant (run-timeline ms, the playhead). Only events with "
            "ts_ms <= as_of_ms are used. Default: end of the known timeline."
        ),
    ),
]


@router.get("/overview", response_model=RunOverview)
async def overview(
    run_id: RunIdPath,
    service: AnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
) -> RunOverview:
    """Manager summary: table counts, cleaning performance, visitor counts per camera,
    attention items and diagnostics, all at `as_of_ms`."""
    return await service.overview(run_id, camera_id=camera_id, as_of_ms=as_of_ms)


@router.get("/tables", response_model=TablesAnalytics)
async def tables(
    run_id: RunIdPath,
    service: AnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
) -> TablesAnalytics:
    """Current state and time-weighted utilization of every known table."""
    return await service.tables(run_id, camera_id=camera_id, as_of_ms=as_of_ms)


@router.get("/incidents", response_model=IncidentsAnalytics)
async def incidents(
    run_id: RunIdPath,
    service: AnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
    status: Annotated[
        list[IncidentStatus] | None,
        Query(description="Repeatable: open, review, resolved. Default: all."),
    ] = None,
) -> IncidentsAnalytics:
    """Cleaning incidents (producer incident IDs) and cleaning performance at `as_of_ms`.

    `performance` always covers every incident in scope; `status` filters the list only.
    """
    return await service.incidents(
        run_id, camera_id=camera_id, as_of_ms=as_of_ms, statuses=status or ()
    )


@router.get("/visitors", response_model=VisitorsAnalytics)
async def visitors(
    run_id: RunIdPath,
    service: AnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
) -> VisitorsAnalytics:
    """Confirmed entries/exits, counter interactions and lost tracks, per camera."""
    return await service.visitors(run_id, camera_id=camera_id, as_of_ms=as_of_ms)


@router.get("/timeseries", response_model=TimeseriesAnalytics)
async def timeseries(
    run_id: RunIdPath,
    service: AnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
    bucket_ms: Annotated[
        int,
        Query(
            description="Bucket size in ms; one of "
            + ", ".join(str(value) for value in ALLOWED_BUCKET_MS)
            + ".",
        ),
    ] = DEFAULT_BUCKET_MS,
) -> TimeseriesAnalytics:
    """Event counts per bucket and state values at bucket ends, over [0, as_of_ms].

    `camera_id` is required when the run has more than one camera (422
    `camera_required`).
    """
    return await service.timeseries(
        run_id, bucket_ms=bucket_ms, camera_id=camera_id, as_of_ms=as_of_ms
    )
