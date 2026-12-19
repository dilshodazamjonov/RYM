"""Queue, journey/zone and heatmap analytics from persisted Stage 4B streams (5B.2).

Each method is one read transaction with a fixed number of queries. Raw spatial
rows are never loaded: the heatmap is aggregated in SQL into at most 96 x 96
cells. Cameras are never merged; with several stream cameras `camera_id` is required.
"""

from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.core.errors import InvalidQueryError, RunNotFoundError
from delever_visitors.domain.analytics.errors import CameraSelectionRequiredError
from delever_visitors.domain.analytics.models import Timeline, UnavailableMetric
from delever_visitors.domain.analytics.scope import latest_event_in_scope
from delever_visitors.domain.analytics.timeline import (
    DEFAULT_BUCKET_MS,
    check_bucket_ms,
    resolve_timeline,
)
from delever_visitors.domain.analytics.visitor_streams import (
    HEATMAP_FILTERS,
    MAX_GRID,
    MIN_GRID,
    HeatmapAnalytics,
    HeatmapGrid,
    JourneysAnalytics,
    QueueAnalytics,
    StreamAvailability,
    StreamContext,
    StreamCoverage,
    build_journeys,
    build_queue,
    heatmap_cells,
)
from delever_visitors.domain.media import RunMedia
from delever_visitors.domain.queries import EventQuery
from delever_visitors.domain.runs import AnalysisRun
from delever_visitors.domain.visitor_records import STREAM_MODELS
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository
from delever_visitors.infrastructure.database.visitor_stream_repositories import (
    StreamImportInfo,
    VisitorStreamRepository,
    spatial_totals,
    stream_cameras,
    zone_located_ms,
)

DEFAULT_GRID_W: Final = 32
DEFAULT_GRID_H: Final = 18


@dataclass(frozen=True, slots=True)
class _Scope:
    run: AnalysisRun
    camera_id: str
    timeline: Timeline
    imports: dict[str, StreamImportInfo]
    context: StreamContext
    coverage: StreamCoverage
    availability: list[StreamAvailability]


class VisitorAnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._runs = RunRepository(session)
        self._events = EventRepository(session)
        self._streams = VisitorStreamRepository(session)

    async def _scope(self, run_id: str, camera_id: str | None, as_of_ms: int | None) -> _Scope:
        EventQuery(camera_id=camera_id, to_ts_ms=as_of_ms)  # identifier and bound checks
        run = await self._runs.get(run_id)
        if run is None:
            raise RunNotFoundError(run_id)
        summaries = await self._events.camera_summaries(run_id)
        with_streams = await stream_cameras(self._session, run_id)
        if camera_id is None:
            candidates = with_streams or sorted({s.camera_id for s in summaries})
            if len(candidates) > 1:
                raise CameraSelectionRequiredError(run_id, tuple(candidates), "visitor analytics")
            if not candidates:
                raise InvalidQueryError(f"Run {run_id!r} has no visitor data; pass camera_id")
            camera_id = candidates[0]
        imports = await self._streams.imports(run_id, camera_id)
        provenance = next(iter(imports.values())).provenance if imports else {}
        context = StreamContext(provenance)
        timeline = resolve_timeline(
            as_of_ms,
            run_duration_ms=run.duration_ms,
            latest_event_ms=latest_event_in_scope(summaries, camera_id),
            coverage_end_ms=context.coverage_end_ms,
        )
        coverage = StreamCoverage(
            processed_start_ms=context.coverage_start_ms,
            processed_end_ms=context.coverage_end_ms,
            observed_until_ms=context.observed_end(timeline.as_of_ms),
            config=provenance.get("config"),
            config_status=provenance.get("config_status"),
            export_run_id=provenance.get("export_run_id"),
        )
        availability = [
            StreamAvailability(
                stream=name,
                available=name in imports,
                record_count=imports[name].record_count if name in imports else None,
                source_name=imports[name].source_name if name in imports else None,
                reason=None if name in imports else "stream not imported for this run and camera",
            )
            for name in STREAM_MODELS
        ]
        return _Scope(run, camera_id, timeline, imports, context, coverage, availability)

    async def queue(
        self,
        run_id: str,
        *,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
        bucket_ms: int = DEFAULT_BUCKET_MS,
    ) -> QueueAnalytics:
        check_bucket_ms(bucket_ms, 0)
        async with self._session.begin():
            scope = await self._scope(run_id, camera_id, as_of_ms)
            as_of = scope.timeline.as_of_ms
            check_bucket_ms(bucket_ms, as_of)
            samples = (
                await self._streams.queue_samples(run_id, scope.camera_id, as_of)
                if "queue_samples" in scope.imports
                else []
            )
            stays = (
                await self._streams.zone_stays_started(run_id, scope.camera_id, as_of)
                if "zone_interactions" in scope.imports
                else []
            )
        result = build_queue(
            run_id=run_id,
            camera_id=scope.camera_id,
            timeline=scope.timeline,
            context=scope.context,
            samples=samples,
            stays=stays,
            bucket_ms=bucket_ms,
            availability=scope.availability,
            coverage=scope.coverage,
        )
        if "queue_samples" not in scope.imports:
            missing = UnavailableMetric(
                metric="queue_length", reason="queue_samples.jsonl not imported"
            )
            result = result.model_copy(
                update={"unavailable_metrics": [missing, *result.unavailable_metrics]}
            )
        return result

    async def journeys(
        self, run_id: str, *, camera_id: str | None = None, as_of_ms: int | None = None
    ) -> JourneysAnalytics:
        async with self._session.begin():
            scope = await self._scope(run_id, camera_id, as_of_ms)
            as_of = scope.timeline.as_of_ms
            sessions = (
                await self._streams.sessions_started(run_id, scope.camera_id, as_of)
                if "sessions" in scope.imports
                else None
            )
            stays = (
                await self._streams.zone_stays_started(run_id, scope.camera_id, as_of)
                if "zone_interactions" in scope.imports
                else None
            )
        return build_journeys(
            run_id=run_id,
            camera_id=scope.camera_id,
            timeline=scope.timeline,
            context=scope.context,
            sessions=sessions,
            stays=stays,
            availability=scope.availability,
            coverage=scope.coverage,
        )

    async def heatmap(
        self,
        run_id: str,
        *,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
        from_ms: int = 0,
        grid_w: int = DEFAULT_GRID_W,
        grid_h: int = DEFAULT_GRID_H,
    ) -> HeatmapAnalytics:
        for name, value in (("grid_w", grid_w), ("grid_h", grid_h)):
            if not MIN_GRID <= value <= MAX_GRID:
                raise InvalidQueryError(f"{name} must be between {MIN_GRID} and {MAX_GRID}")
        if from_ms < 0:
            raise InvalidQueryError("from_ms must be non-negative")
        async with self._session.begin():
            scope = await self._scope(run_id, camera_id, as_of_ms)
            as_of = scope.timeline.as_of_ms
            if from_ms > as_of:
                raise InvalidQueryError("from_ms must not be after as_of_ms")
            available = "spatial_observations" in scope.imports
            cells: list[tuple[int, int, int, int]] = []
            total_ms = bins = check_ms = check_bins = 0
            zone_ms: dict[str, int] = {}
            if available:
                cells, total_ms, bins = await self._streams.heatmap_cells(
                    run_id,
                    scope.camera_id,
                    from_ms=from_ms,
                    to_ms=as_of,
                    grid_w=grid_w,
                    grid_h=grid_h,
                )
                check_ms, check_bins = await spatial_totals(
                    self._session, run_id, scope.camera_id, from_ms=from_ms, to_ms=as_of
                )
                zone_ms = await zone_located_ms(
                    self._session, run_id, scope.camera_id, from_ms=from_ms, to_ms=as_of
                )
        bin_ms = scope.context.threshold("spatial", "bin_ms")
        start = scope.context.coverage_start_ms or 0
        included_until = (
            start + ((as_of - start) // bin_ms) * bin_ms if bin_ms and as_of >= start else as_of
        )
        grid = heatmap_cells(grid_w, grid_h, cells) if available else None
        unavailable = (
            []
            if available
            else [
                UnavailableMetric(
                    metric="movement_heatmap", reason="spatial_observations.jsonl not imported"
                )
            ]
        )
        mass: dict[str, Any] = {
            "cells_sum_ms": total_ms,
            "eligible_weight_ms": check_ms,
            "cells_bins": bins,
            "eligible_bins": check_bins,
            "equal": total_ms == check_ms and bins == check_bins,
        }
        return HeatmapAnalytics(
            run_id=run_id,
            camera_id=scope.camera_id,
            timeline=scope.timeline,
            coverage=scope.coverage,
            grid=HeatmapGrid(width=grid_w, height=grid_h),
            window_from_ms=from_ms,
            included_until_ms=min(included_until, as_of),
            cells=grid,
            total_person_seconds=round(total_ms / 1000, 3) if available else None,
            max_cell_person_seconds=(
                max((max(row) for row in grid), default=0.0) if grid is not None else None
            ),
            bins_included=bins,
            zone_located_person_seconds=(
                {zone: round(ms / 1000, 3) for zone, ms in zone_ms.items()} if available else None
            ),
            mass_check=mass,
            filters=list(HEATMAP_FILTERS),
            availability=scope.availability,
            unavailable_metrics=unavailable,
        )

    async def media(self, run_id: str) -> tuple[AnalysisRun, list[RunMedia]]:
        async with self._session.begin():
            run = await self._runs.get(run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            media = await self._streams.list_media(run_id)
        return run, media
