"""Analytics for one run at a recording timestamp (Stage 5B.1).

Each public method is one read transaction with a fixed number of queries,
independent of the number of events or tables:

1. the run (404 when unknown; its `duration_ms` and metadata inventory),
2. per-camera event summary (`camera_id`, count, first/latest `ts_ms`),
3. every event of the scope with `ts_ms <= as_of_ms`, in `(ts_ms, event_id)` order.

The events are then projected in memory by the pure functions in
`domain.analytics` (one replay per request). The scope is bounded by
`MAX_ANALYTICS_EVENTS`: a larger scope is refused, never silently truncated.
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.core.errors import RunNotFoundError
from delever_visitors.domain.analytics.errors import AnalyticsQueryTooLargeError
from delever_visitors.domain.analytics.inventory import CameraInventory, parse_run_inventory
from delever_visitors.domain.analytics.models import (
    Diagnostic,
    IncidentsAnalytics,
    IncidentStatus,
    RunOverview,
    TablesAnalytics,
    Timeline,
    TimeseriesAnalytics,
    VisitorsAnalytics,
)
from delever_visitors.domain.analytics.projection import (
    Projection,
    incidents_response,
    overview_response,
    project,
    tables_response,
    visitors_response,
)
from delever_visitors.domain.analytics.scope import (
    available_cameras,
    latest_event_in_scope,
    require_single_camera,
)
from delever_visitors.domain.analytics.timeline import (
    ALLOWED_BUCKET_MS,
    check_bucket_ms,
    resolve_timeline,
)
from delever_visitors.domain.analytics.timeseries import build_timeseries
from delever_visitors.domain.events import Event
from delever_visitors.domain.queries import EventQuery
from delever_visitors.domain.runs import AnalysisRun
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository

MAX_ANALYTICS_EVENTS: Final = 200_000


@dataclass(frozen=True, slots=True)
class AnalyticsInput:
    run: AnalysisRun
    camera_id: str | None
    cameras: list[str]
    timeline: Timeline
    inventories: dict[str, CameraInventory]
    inventory_diagnostics: list[Diagnostic]
    events: list[Event]

    def project(self) -> Projection:
        return project(
            self.events,
            run_id=self.run.run_id,
            timeline=self.timeline,
            inventories=self.inventories,
            camera_id=self.camera_id,
            extra_diagnostics=self.inventory_diagnostics,
        )


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._runs = RunRepository(session)
        self._events = EventRepository(session)

    async def load(
        self,
        run_id: str,
        *,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
        single_camera_for: str | None = None,
    ) -> AnalyticsInput:
        """Read everything a projection needs in one transaction."""
        # Validates identifiers and as_of_ms like the event list endpoint does.
        EventQuery(camera_id=camera_id, to_ts_ms=as_of_ms)
        async with self._session.begin():
            run = await self._runs.get(run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            inventories, inventory_diagnostics = parse_run_inventory(run.metadata)
            summaries = await self._events.camera_summaries(run_id)
            cameras = available_cameras(summaries, inventories)
            if single_camera_for is not None:
                require_single_camera(run_id, cameras, camera_id, single_camera_for)
            timeline = resolve_timeline(
                as_of_ms,
                run_duration_ms=run.duration_ms,
                latest_event_ms=latest_event_in_scope(summaries, camera_id),
            )
            if camera_id is not None and camera_id not in cameras:
                timeline = timeline.model_copy(
                    update={
                        "limitations": [
                            *timeline.limitations,
                            f"Camera {camera_id!r} has no stored events or inventory in this run.",
                        ]
                    }
                )
            events = await self._events.list_for_analytics(
                run_id,
                camera_id=camera_id,
                to_ts_ms=timeline.as_of_ms,
                limit=MAX_ANALYTICS_EVENTS,
            )
        if len(events) > MAX_ANALYTICS_EVENTS:
            raise AnalyticsQueryTooLargeError(run_id, MAX_ANALYTICS_EVENTS)
        return AnalyticsInput(
            run=run,
            camera_id=camera_id,
            cameras=cameras,
            timeline=timeline,
            inventories=inventories,
            inventory_diagnostics=inventory_diagnostics,
            events=events,
        )

    async def overview(
        self, run_id: str, *, camera_id: str | None = None, as_of_ms: int | None = None
    ) -> RunOverview:
        data = await self.load(run_id, camera_id=camera_id, as_of_ms=as_of_ms)
        return overview_response(
            data.project(), run_status=data.run.status.value, cameras=data.cameras
        )

    async def tables(
        self, run_id: str, *, camera_id: str | None = None, as_of_ms: int | None = None
    ) -> TablesAnalytics:
        data = await self.load(run_id, camera_id=camera_id, as_of_ms=as_of_ms)
        return tables_response(data.project())

    async def incidents(
        self,
        run_id: str,
        *,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
        statuses: Collection[IncidentStatus] = (),
    ) -> IncidentsAnalytics:
        data = await self.load(run_id, camera_id=camera_id, as_of_ms=as_of_ms)
        return incidents_response(data.project(), statuses)

    async def visitors(
        self, run_id: str, *, camera_id: str | None = None, as_of_ms: int | None = None
    ) -> VisitorsAnalytics:
        data = await self.load(run_id, camera_id=camera_id, as_of_ms=as_of_ms)
        return visitors_response(data.project())

    async def timeseries(
        self,
        run_id: str,
        *,
        bucket_ms: int,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
    ) -> TimeseriesAnalytics:
        if bucket_ms not in ALLOWED_BUCKET_MS:
            check_bucket_ms(bucket_ms, 0)  # raises InvalidQueryError before any query
        data = await self.load(
            run_id, camera_id=camera_id, as_of_ms=as_of_ms, single_camera_for="a time series"
        )
        return build_timeseries(
            data.events,
            run_id=run_id,
            timeline=data.timeline,
            inventories=data.inventories,
            bucket_ms=bucket_ms,
            camera_id=camera_id,
        )
