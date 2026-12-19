"""Queue, journeys/zones, heatmap and media timing (Stage 5B.2, feature switch).

All replay-aware: `as_of_ms` is the playhead (inclusive), default the end of the
known timeline. Cameras are never merged (422 `camera_required` when ambiguous).
"""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from delever_visitors.api.dependencies import VisitorAnalyticsServiceDep
from delever_visitors.api.routes import ERROR_RESPONSES, RunIdPath
from delever_visitors.domain.analytics.timeline import ALLOWED_BUCKET_MS, DEFAULT_BUCKET_MS
from delever_visitors.domain.analytics.visitor_streams import (
    MAX_GRID,
    MIN_GRID,
    HeatmapAnalytics,
    JourneysAnalytics,
    QueueAnalytics,
)
from delever_visitors.domain.media import RunMedia

router = APIRouter(
    prefix="/api/v1/runs/{run_id}", tags=["visitor analytics"], responses=ERROR_RESPONSES
)

CameraQuery = Annotated[str | None, Query(min_length=1, max_length=256, pattern=r"^\S+$")]
AsOfQuery = Annotated[int | None, Query(ge=0, description="Replay instant (playhead, ms).")]


@router.get("/analytics/queue", response_model=QueueAnalytics)
async def queue(
    run_id: RunIdPath,
    service: VisitorAnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
    bucket_ms: Annotated[
        int, Query(description="One of " + ", ".join(map(str, ALLOWED_BUCKET_MS)))
    ] = DEFAULT_BUCKET_MS,
) -> QueueAnalytics:
    """Queue length now, peak, time-weighted mean over covered time, gaps, completed waits."""
    return await service.queue(run_id, camera_id=camera_id, as_of_ms=as_of_ms, bucket_ms=bucket_ms)


@router.get("/analytics/journeys", response_model=JourneysAnalytics)
async def journeys(
    run_id: RunIdPath,
    service: VisitorAnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
) -> JourneysAnalytics:
    """Sessions, journeys, counter interactions and zone dwell at `as_of_ms`."""
    return await service.journeys(run_id, camera_id=camera_id, as_of_ms=as_of_ms)


@router.get("/analytics/heatmap", response_model=HeatmapAnalytics)
async def heatmap(
    run_id: RunIdPath,
    service: VisitorAnalyticsServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
    from_ms: Annotated[int, Query(ge=0, description="Window start (ms).")] = 0,
    grid_w: Annotated[int, Query(ge=MIN_GRID, le=MAX_GRID)] = 32,
    grid_h: Annotated[int, Query(ge=MIN_GRID, le=MAX_GRID)] = 18,
) -> HeatmapAnalytics:
    """Observed person-seconds per normalised image cell (origin top-left)."""
    return await service.heatmap(
        run_id,
        camera_id=camera_id,
        as_of_ms=as_of_ms,
        from_ms=from_ms,
        grid_w=grid_w,
        grid_h=grid_h,
    )


class MediaResponse(BaseModel):
    run_id: str
    run_duration_ms: int | None = Field(description="Verified run duration, if recorded.")
    cameras: list[RunMedia]
    offset_rule: str = "media_position_ms = ts_ms - offset_ms"


@router.get("/media", response_model=MediaResponse)
async def media(run_id: RunIdPath, service: VisitorAnalyticsServiceDep) -> MediaResponse:
    """Recording timing per camera. `media_id` is a file name only; no path is exposed."""
    run, items = await service.media(run_id)
    return MediaResponse(run_id=run.run_id, run_duration_ms=run.duration_ms, cameras=items)
