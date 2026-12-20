"""Turn a finished `Replay` into the analytics response models.

`project` computes every section once (tables, incidents, cleaning performance,
visitors, attention items, diagnostics) so one request never replays the events
twice. Endpoints pick the sections they return.
"""

import statistics
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from delever_visitors.domain.analytics.inventory import CameraInventory
from delever_visitors.domain.analytics.models import (
    AttentionItem,
    CameraVisitorMetrics,
    CleaningIncident,
    CleaningPerformance,
    CounterZoneCounts,
    Diagnostic,
    DurationStats,
    GateCounts,
    IncidentRef,
    IncidentsAnalytics,
    IncidentStatus,
    InventoryStatus,
    LocationIssue,
    RunOverview,
    SeatZoneView,
    TableCounts,
    TableRef,
    TablesAnalytics,
    TableSnapshot,
    TableUtilization,
    Timeline,
    UnavailableMetric,
    VisitorsAnalytics,
)
from delever_visitors.domain.analytics.replay import (
    RELIABLE_STATES,
    CameraVisitors,
    IncidentTrack,
    Replay,
    TableTrack,
    replay_events,
    scoped_inventories,
)
from delever_visitors.domain.analytics.timeline import TIMELINE_START_MS
from delever_visitors.domain.events import Event
from delever_visitors.domain.tables import TableState

UNAVAILABLE_VISITOR_METRICS: Final[tuple[UnavailableMetric, ...]] = tuple(
    UnavailableMetric(metric=metric, reason=reason)
    for metric, reason in (
        (
            "completed_visitor_journey_duration",
            "Needs Stage 4B sessions.jsonl, which is not integrated into the backend yet.",
        ),
        (
            "verified_journey_completeness",
            "Needs Stage 4B sessions.jsonl, which is not integrated into the backend yet.",
        ),
        (
            "queue_waiting_duration",
            "Needs Stage 4B zone_interactions/queue_samples, not integrated yet.",
        ),
        (
            "queue_abandonment",
            "Needs Stage 4B zone_interactions/queue_samples, not integrated yet.",
        ),
        (
            "complete_journeys_without_counter_interaction",
            "Needs Stage 4B sessions.jsonl, which is not integrated into the backend yet.",
        ),
        (
            "visitor_movement_heatmap",
            "Needs Stage 4B spatial_observations.jsonl, not integrated yet.",
        ),
    )
)

VISITOR_NOTES: Final[tuple[str, ...]] = (
    "Counts are confirmed line crossings and observed events, not people; tracker "
    "identities fragment, so one person can have several track_ids.",
    "Only monitored gates are counted; other entrances of the venue are not observed.",
    "cashier_visited is an observed counter interaction, not a purchase.",
    "track_lost is never counted as an exit.",
    "entries_minus_exits is a net crossing count, not current occupancy.",
    "Cameras are reported separately and never summed (e.g. G420 and G421).",
)

INVENTORY_NOTE: Final = (
    "Inventory covers only cameras whose configuration was supplied with the run; it "
    "is not the restaurant's complete table list."
)


@dataclass(frozen=True, slots=True)
class Projection:
    run_id: str
    camera_id: str | None
    timeline: Timeline
    tables: list[TableSnapshot]
    counts: TableCounts
    inventory: InventoryStatus
    incidents: list[CleaningIncident]
    performance: CleaningPerformance
    visitors: list[CameraVisitorMetrics]
    attention: list[AttentionItem]
    diagnostics: list[Diagnostic]
    event_count: int
    # (camera_id, table_id) -> (start_ms, state) of each state segment up to as_of (8B.1).
    table_histories: dict[tuple[str, str], tuple[tuple[int, TableState], ...]] = field(
        default_factory=dict
    )


# --- Helpers ----------------------------------------------------------------------------


def duration_stats(values: Sequence[int]) -> DurationStats:
    if not values:
        return DurationStats(count=0, mean_ms=None, median_ms=None, min_ms=None, max_ms=None)
    return DurationStats(
        count=len(values),
        mean_ms=round(statistics.fmean(values), 1),
        median_ms=round(float(statistics.median(values)), 1),
        min_ms=min(values),
        max_ms=max(values),
    )


def _pct(numerator: int, denominator: int) -> float | None:
    return None if denominator <= 0 else round(numerator * 100 / denominator, 2)


def _seconds(ms: int) -> str:
    return f"{ms // 1000} s" if ms < 120_000 else f"{ms // 60_000} min"


# --- Tables -----------------------------------------------------------------------------


@dataclass(slots=True)
class _TableTimes:
    utilization: TableUtilization
    dirty_to_clear: list[int]


def _table_times(track: TableTrack, as_of_ms: int) -> _TableTimes:
    window = as_of_ms - TIMELINE_START_MS
    durations = dict.fromkeys(TableState, 0)
    completed_occupancy: list[int] = []
    dirty_to_clear: list[int] = []
    incomplete = 0
    segments = track.segments
    for index, segment in enumerate(segments):
        is_last = index == len(segments) - 1
        end = as_of_ms if is_last else segments[index + 1].start_ms
        length = end - segment.start_ms
        durations[segment.state] += length
        if is_last:
            continue
        following = segments[index + 1].state
        if segment.state is TableState.OCCUPIED:
            if segment.start_observed and following in RELIABLE_STATES:
                completed_occupancy.append(length)
            else:
                incomplete += 1
        elif (
            segment.state is TableState.DIRTY
            and segment.start_observed
            and following is TableState.CLEAR
            and not segments[index + 1].is_dismissal
        ):
            dirty_to_clear.append(length)

    unobserved = window if not segments else segments[0].start_ms - TIMELINE_START_MS
    reliable = (
        durations[TableState.OCCUPIED] + durations[TableState.CLEAR] + durations[TableState.DIRTY]
    )
    current = track.current
    occupied_now = current is not None and current.state is TableState.OCCUPIED
    utilization = TableUtilization(
        window_ms=window,
        unobserved_ms=unobserved,
        occupied_ms=durations[TableState.OCCUPIED],
        clear_ms=durations[TableState.CLEAR],
        dirty_ms=durations[TableState.DIRTY],
        unknown_ms=durations[TableState.UNKNOWN],
        reliable_observed_ms=reliable,
        occupancy_pct=_pct(durations[TableState.OCCUPIED], reliable),
        observation_coverage_pct=_pct(reliable, window),
        completed_occupancy_episodes=duration_stats(completed_occupancy),
        incomplete_occupancy_episodes=incomplete,
        current_occupancy_ms=(as_of_ms - current.start_ms) if occupied_now and current else None,
        current_occupancy_start_observed=current.start_observed
        if occupied_now and current
        else None,
        dirty_to_clear=duration_stats(dirty_to_clear),
    )
    return _TableTimes(utilization=utilization, dirty_to_clear=dirty_to_clear)


def _table_snapshot(
    track: TableTrack,
    times: _TableTimes,
    active: Sequence[IncidentTrack],
    as_of_ms: int,
) -> TableSnapshot:
    current = track.current
    state = track.current_state
    latest_active = max(active, key=lambda item: (item.first_ts_ms, item.incident_id), default=None)
    issue = track.location_issue
    return TableSnapshot(
        camera_id=track.camera_id,
        table_id=track.table_id,
        in_inventory=track.in_inventory,
        excluded=track.excluded,
        zone=track.zone,
        seat_count=track.seat_count,
        observed=current is not None,
        current_state=state,
        state_since_ms=current.start_ms if current else None,
        state_since_observed=current.start_observed if current else None,
        observed_state_duration_ms=(as_of_ms - current.start_ms) if current else None,
        latest_event_id=track.latest_event_id,
        latest_reason=track.latest_reason,
        confidence=track.confidence,
        available=state is TableState.CLEAR and not active and not track.excluded,
        requires_attention=not track.excluded and (state is TableState.DIRTY or bool(active)),
        dirty_monitoring=(
            "disabled_in_config"
            if not track.monitor_dirty
            else "disabled"
            if track.dirty_monitoring_disabled_at_ms is not None
            else "enabled"
        ),
        dirty_monitoring_disabled_at_ms=track.dirty_monitoring_disabled_at_ms,
        table_outline=(
            [(x, y) for x, y in entry.table_outline]
            if (entry := track.inventory_entry) is not None and entry.table_outline is not None
            else None
        ),
        seat_zones=(
            [
                SeatZoneView(seat_id=zone.seat_id, polygon=[(x, y) for x, y in zone.polygon])
                for zone in entry.seat_zones
            ]
            if (entry := track.inventory_entry) is not None and entry.seat_zones is not None
            else None
        ),
        active_incident_id=latest_active.incident_id if latest_active else None,
        utilization=times.utilization,
        location_issue=(
            LocationIssue(
                event_id=issue.event_id,
                ts_ms=issue.ts_ms,
                opportunity_count=issue.opportunity_count,
                selection_count=issue.selection_count,
                reason=issue.reason,
            )
            if issue is not None
            else None
        ),
    )


def _inventory_status(
    replay: Replay, inventories: Mapping[str, CameraInventory]
) -> InventoryStatus:
    observed_cameras = sorted(
        {track.camera_id for track in replay.tables.values() if track.current}
    )
    incident_cameras = {incident.camera_id for incident in replay.incidents.values()}
    table_cameras = sorted(set(observed_cameras) | incident_cameras)
    not_listed = [
        TableRef(camera_id=track.camera_id, table_id=track.table_id)
        for track in sorted(replay.tables.values(), key=lambda t: (t.camera_id, t.table_id))
        if not track.in_inventory
    ]
    never_observed = [
        TableRef(camera_id=track.camera_id, table_id=track.table_id)
        for track in sorted(replay.tables.values(), key=lambda t: (t.camera_id, t.table_id))
        if track.in_inventory and track.current is None
    ]
    complete = (
        bool(inventories)
        and not not_listed
        and all(camera in inventories for camera in table_cameras)
    )
    return InventoryStatus(
        source="run_metadata" if inventories else "none",
        cameras_with_inventory=sorted(inventories),
        cameras_with_table_events=table_cameras,
        configured_tables=sum(len(inventory.tables) for inventory in inventories.values()),
        tables_not_in_inventory=not_listed,
        configured_tables_never_observed=never_observed,
        complete=complete,
        note=INVENTORY_NOTE,
    )


# --- Incidents --------------------------------------------------------------------------


def _incident(
    run_id: str, incident: IncidentTrack, replay: Replay, as_of_ms: int
) -> tuple[CleaningIncident, list[Diagnostic]]:
    opened, review, resolved, dismissed, unconfirmed = (
        incident.opened,
        incident.review,
        incident.resolved,
        incident.dismissed,
        incident.unconfirmed,
    )
    ending = incident.ending
    codes = list(incident.codes)
    diagnostics: list[Diagnostic] = []

    def diagnose(code: str, detail: str, event_ids: list[str]) -> None:
        codes.append(code)
        diagnostics.append(
            Diagnostic(
                code=code,
                camera_id=incident.camera_id,
                table_id=incident.table_id,
                incident_id=incident.incident_id,
                event_ids=event_ids,
                detail=detail,
            )
        )

    opened_at = opened.ts_ms if opened else None
    resolved_at = resolved.ts_ms if resolved else None
    ended_at = ending.ts_ms if ending else None
    active = incident.active

    track = replay.tables.get((incident.camera_id, incident.table_id))
    episode = track.dirty_episode(opened_at) if track and opened_at is not None else None
    dirty_since = episode.classified_at_ms if episode else None
    dirty_observed = episode.classified_observed if episode else None
    departure = episode.departure_ms if episode else None
    arrival = episode.arrival_ms if episode else None
    clear_since = resolved.clear_since_ms if resolved else None

    if opened is None:
        present = [
            event.event_id
            for event in (review, resolved, dismissed, unconfirmed)
            if event is not None
        ]
        diagnose(
            "missing_opening_event",
            "no cleaning_opened is stored at or before as_of_ms for this incident",
            present,
        )

    dirty_to_open = (
        opened_at - dirty_since if opened_at is not None and dirty_since is not None else None
    )
    dirty_to_resolution = (
        resolved_at - dirty_since if resolved_at is not None and dirty_since is not None else None
    )
    window_start = dirty_since if dirty_since is not None else opened_at
    window_end = ended_at if ended_at is not None else as_of_ms
    unobserved = (
        track.unknown_ms_between(window_start, window_end)
        if track is not None and window_start is not None
        else None
    )

    # Producer-reported values (contract 1.1) are checked for internal consistency only;
    # they measure different things from the timestamp differences above (see
    # docs/table_contract.md) and are never compared with them.
    producer_since = next(
        (
            e.dirty_since_ms
            for e in (opened, ending)
            if e is not None and e.dirty_since_ms is not None
        ),
        None,
    )
    if opened is not None and opened.dirty_since_ms is not None:
        wall = opened.ts_ms - opened.dirty_since_ms
        if opened.duration_ms > wall:
            diagnose(
                "producer_open_duration_inconsistent",
                f"cleaning_opened duration_ms={opened.duration_ms} (observed dirty time) "
                f"exceeds ts_ms - dirty_since_ms = {wall}; the producer value is unchanged",
                [opened.event_id],
            )
    if (
        resolved is not None
        and resolved.clear_since_ms is not None
        and resolved.dirty_since_ms is not None
        and resolved.duration_ms != resolved.clear_since_ms - resolved.dirty_since_ms
    ):
        diagnose(
            "producer_resolution_duration_inconsistent",
            f"cleaning_resolved duration_ms={resolved.duration_ms} differs from "
            f"clear_since_ms - dirty_since_ms = "
            f"{resolved.clear_since_ms - resolved.dirty_since_ms}; the producer value is "
            "unchanged",
            [resolved.event_id],
        )

    model = CleaningIncident(
        incident_id=incident.incident_id,
        run_id=run_id,
        camera_id=incident.camera_id,
        table_id=incident.table_id,
        status=incident.status,
        active=active,
        camera_verified=resolved is not None,
        review_status="requested" if review is not None else "not_requested",
        opened_at_ms=opened_at,
        opening_event_id=opened.event_id if opened else None,
        review_requested_at_ms=review.ts_ms if review else None,
        resolved_at_ms=resolved_at,
        resolution_event_id=resolved.event_id if resolved else None,
        dismissed_at_ms=dismissed.ts_ms if dismissed else None,
        dismissal_event_id=dismissed.event_id if dismissed else None,
        dismissal_reason=dismissed.reason if dismissed else None,
        ended_at_ms=ended_at,
        elapsed_since_open_ms=as_of_ms - opened_at if active and opened_at is not None else None,
        alert_to_resolution_ms=(
            resolved_at - opened_at if resolved_at is not None and opened_at is not None else None
        ),
        departure_at_ms=departure,
        arrival_at_ms=arrival,
        occupancy_duration_ms=(
            departure - arrival if departure is not None and arrival is not None else None
        ),
        dirty_duration_ms=(
            clear_since - departure if clear_since is not None and departure is not None else None
        ),
        turnaround_ms=(
            resolved_at - departure if resolved_at is not None and departure is not None else None
        ),
        dirty_since_ms=dirty_since,
        dirty_start_observed=dirty_observed,
        departure_to_dirty_ms=(
            dirty_since - departure if dirty_since is not None and departure is not None else None
        ),
        producer_dirty_since_ms=producer_since,
        camera_clear_since_ms=resolved.clear_since_ms if resolved else None,
        unobserved_ms=unobserved,
        time_since_dirty_ms=as_of_ms - dirty_since if active and dirty_since is not None else None,
        dirty_to_open_ms=dirty_to_open,
        dirty_to_resolution_ms=dirty_to_resolution,
        producer_open_duration_ms=opened.duration_ms if opened else None,
        producer_resolution_duration_ms=resolved.duration_ms if resolved else None,
        producer_review_duration_ms=review.duration_ms if review else None,
        confidence=opened.confidence if opened else None,
        reason=opened.reason if opened else None,
        review_reason=review.reason if review else None,
        resolution_reason=(
            resolved.reason if resolved else unconfirmed.reason if unconfirmed else None
        ),
        snapshot_path=opened.snapshot_path if opened else None,
        resolution_snapshot_path=resolved.snapshot_path if resolved else None,
        diagnostic_codes=sorted(set(codes)),
    )
    return model, diagnostics


def _incident_sort_key(incident: CleaningIncident) -> tuple[int, str, str]:
    first = incident.opened_at_ms
    if first is None:
        candidates = [
            incident.review_requested_at_ms,
            incident.resolved_at_ms,
            incident.dismissed_at_ms,
        ]
        first = min(value for value in candidates if value is not None)
    return (first, incident.camera_id, incident.incident_id)


def _performance(
    incidents: Sequence[CleaningIncident],
    tables: Sequence[TableSnapshot],
    dirty_to_clear: Sequence[int],
) -> CleaningPerformance:
    active = [incident for incident in incidents if incident.active]
    completed = [
        incident.alert_to_resolution_ms
        for incident in incidents
        if incident.alert_to_resolution_ms is not None
    ]
    oldest = min(
        (incident for incident in active if incident.opened_at_ms is not None),
        key=lambda item: (item.opened_at_ms, item.camera_id, item.incident_id),
        default=None,
    )
    oldest_ref = None
    if oldest is not None and oldest.opened_at_ms is not None:
        oldest_ref = IncidentRef(
            incident_id=oldest.incident_id,
            camera_id=oldest.camera_id,
            table_id=oldest.table_id,
            status=oldest.status,
            opened_at_ms=oldest.opened_at_ms,
            elapsed_since_open_ms=oldest.elapsed_since_open_ms or 0,
        )
    return CleaningPerformance(
        incidents_total=len(incidents),
        opened_incidents=sum(incident.opened_at_ms is not None for incident in incidents),
        active_incidents=len(active),
        open_incidents=sum(incident.status == "open" for incident in incidents),
        review_incidents=sum(incident.status == "review" for incident in incidents),
        resolved_incidents=sum(incident.status == "resolved" for incident in incidents),
        dismissed_incidents=sum(incident.status == "dismissed" for incident in incidents),
        unconfirmed_incidents=sum(incident.status == "unconfirmed" for incident in incidents),
        incidents_missing_opening=sum(incident.opened_at_ms is None for incident in incidents),
        alert_to_resolution=duration_stats(completed),
        oldest_active_incident=oldest_ref,
        total_observed_dirty_ms=sum(t.utilization.dirty_ms for t in tables if not t.excluded),
        dirty_to_clear=duration_stats(dirty_to_clear),
    )


# --- Visitors ---------------------------------------------------------------------------


def _zone_key(zone: str | None) -> tuple[int, str]:
    return (1, "") if zone is None else (0, zone)


def _camera_visitors(camera: CameraVisitors) -> CameraVisitorMetrics:
    return CameraVisitorMetrics(
        camera_id=camera.camera_id,
        entries=camera.entries,
        exits=camera.exits,
        entries_minus_exits=camera.entries - camera.exits,
        cashier_visit_events=camera.cashier_visits,
        tracks_with_cashier_visit=len(camera.cashier_tracks),
        track_lost_events=camera.track_lost,
        gates=[
            GateCounts(zone_id=zone, entries=counts[0], exits=counts[1])
            for zone, counts in sorted(camera.gates.items(), key=lambda item: _zone_key(item[0]))
        ],
        counter_zones=[
            CounterZoneCounts(
                zone_id=zone,
                cashier_visit_events=count,
                tracks_with_cashier_visit=len(camera.counter_tracks.get(zone, set())),
            )
            for zone, count in sorted(
                camera.counter_events.items(), key=lambda item: _zone_key(item[0])
            )
        ],
        first_event_ms=camera.first_event_ms,
        latest_event_ms=camera.latest_event_ms,
    )


# --- Attention --------------------------------------------------------------------------

_ATTENTION_ORDER: Final = {
    "cleaning_review": 0,
    "cleaning_open": 1,
    "dirty_without_incident": 2,
    "unknown": 3,
}


def _attention(
    tables: Sequence[TableSnapshot], incidents: Sequence[CleaningIncident], as_of_ms: int
) -> list[AttentionItem]:
    items: list[AttentionItem] = []
    for incident in incidents:
        if incident.status in ("review", "unconfirmed"):
            since = (
                incident.review_requested_at_ms
                if incident.status == "review"
                else incident.ended_at_ms
            )
            elapsed = as_of_ms - since if since is not None else None
            what = (
                "guests sat down before clearing"
                if incident.status == "review"
                else "closed without a confirmed clear surface"
            )
            items.append(
                AttentionItem(
                    kind="cleaning_review",
                    camera_id=incident.camera_id,
                    table_id=incident.table_id,
                    incident_id=incident.incident_id,
                    since_ms=since,
                    elapsed_ms=elapsed,
                    message=f"Table {incident.table_id}: cleaning incident needs review ({what})"
                    + (f", {_seconds(elapsed)} ago" if elapsed is not None else ""),
                )
            )
        elif incident.status == "open":
            since = incident.opened_at_ms
            elapsed = incident.elapsed_since_open_ms
            items.append(
                AttentionItem(
                    kind="cleaning_open",
                    camera_id=incident.camera_id,
                    table_id=incident.table_id,
                    incident_id=incident.incident_id,
                    since_ms=since,
                    elapsed_ms=elapsed,
                    message=f"Table {incident.table_id}: cleaning requested"
                    + (f" {_seconds(elapsed)} ago" if elapsed is not None else ""),
                )
            )
    for table in tables:
        if table.excluded:
            continue
        if table.current_state is TableState.DIRTY and table.active_incident_id is None:
            elapsed = table.observed_state_duration_ms
            items.append(
                AttentionItem(
                    kind="dirty_without_incident",
                    camera_id=table.camera_id,
                    table_id=table.table_id,
                    incident_id=None,
                    since_ms=table.state_since_ms,
                    elapsed_ms=elapsed,
                    message=f"Table {table.table_id}: dirty for {_seconds(elapsed or 0)}, "
                    "no cleaning request from the table pipeline yet",
                )
            )
        elif table.current_state is TableState.UNKNOWN:
            message = (
                f"Table {table.table_id}: state unknown (camera visibility) for "
                f"{_seconds(table.observed_state_duration_ms or 0)}"
                if table.observed
                else f"Table {table.table_id}: not observed yet"
            )
            items.append(
                AttentionItem(
                    kind="unknown",
                    camera_id=table.camera_id,
                    table_id=table.table_id,
                    incident_id=None,
                    since_ms=table.state_since_ms,
                    elapsed_ms=table.observed_state_duration_ms,
                    message=message,
                )
            )
    items.sort(
        key=lambda item: (
            _ATTENTION_ORDER[item.kind],
            item.since_ms if item.since_ms is not None else as_of_ms + 1,
            item.camera_id,
            item.table_id,
            item.incident_id or "",
        )
    )
    return items


# --- Entry point ------------------------------------------------------------------------


def project(
    events: Iterable[Event],
    *,
    run_id: str,
    timeline: Timeline,
    inventories: Mapping[str, CameraInventory],
    camera_id: str | None = None,
    extra_diagnostics: Sequence[Diagnostic] = (),
) -> Projection:
    """Evaluate the run at `timeline.as_of_ms` (pure and deterministic)."""
    as_of = timeline.as_of_ms
    scoped_inventory = scoped_inventories(inventories, camera_id)
    replay = replay_events(events, as_of_ms=as_of, inventories=inventories, camera_id=camera_id)
    active_by_table = replay.active_incidents_by_table()

    tables: list[TableSnapshot] = []
    all_dirty_to_clear: list[int] = []
    for key in sorted(replay.tables):
        track = replay.tables[key]
        times = _table_times(track, as_of)
        if not track.excluded:
            all_dirty_to_clear.extend(times.dirty_to_clear)
        tables.append(_table_snapshot(track, times, active_by_table.get(key, []), as_of))
        if len(active_by_table.get(key, [])) > 1:
            replay.diagnostics.append(
                Diagnostic(
                    code="multiple_active_incidents",
                    camera_id=track.camera_id,
                    table_id=track.table_id,
                    detail=f"{len(active_by_table[key])} active incidents on one table; "
                    "the most recent is shown as active_incident_id",
                )
            )

    counts_state = replay.state_counts()
    counts = TableCounts(
        monitored_tables=counts_state.monitored,
        occupied=counts_state.occupied,
        clear=counts_state.clear,
        available=counts_state.available,
        dirty=counts_state.dirty,
        unknown=counts_state.unknown,
        never_observed=counts_state.never_observed,
        requiring_attention=counts_state.requiring_attention,
        excluded_tables=counts_state.excluded,
    )

    incidents: list[CleaningIncident] = []
    incident_diagnostics: list[Diagnostic] = []
    for incident_track in replay.incidents.values():
        model, diagnostics = _incident(run_id, incident_track, replay, as_of)
        incidents.append(model)
        incident_diagnostics.extend(diagnostics)
    incidents.sort(key=_incident_sort_key)

    visitors = [_camera_visitors(replay.visitors[cam]) for cam in sorted(replay.visitors)]

    diagnostics = [*extra_diagnostics, *replay.diagnostics, *incident_diagnostics]
    return Projection(
        run_id=run_id,
        camera_id=camera_id,
        timeline=timeline,
        tables=tables,
        counts=counts,
        inventory=_inventory_status(replay, scoped_inventory),
        incidents=incidents,
        performance=_performance(incidents, tables, all_dirty_to_clear),
        visitors=visitors,
        attention=_attention(tables, incidents, as_of),
        diagnostics=diagnostics,
        event_count=replay.event_count,
        table_histories={
            key: tuple((seg.start_ms, seg.state) for seg in track.segments)
            for key, track in replay.tables.items()
        },
    )


# --- Response builders ------------------------------------------------------------------


def tables_response(projection: Projection) -> TablesAnalytics:
    return TablesAnalytics(
        run_id=projection.run_id,
        camera_id=projection.camera_id,
        timeline=projection.timeline,
        counts=projection.counts,
        inventory=projection.inventory,
        tables=projection.tables,
        diagnostics=projection.diagnostics,
    )


def incidents_response(
    projection: Projection, statuses: Collection[IncidentStatus] = ()
) -> IncidentsAnalytics:
    wanted = sorted(set(statuses))
    return IncidentsAnalytics(
        run_id=projection.run_id,
        camera_id=projection.camera_id,
        timeline=projection.timeline,
        status_filter=wanted,
        performance=projection.performance,
        incidents=[
            incident for incident in projection.incidents if not wanted or incident.status in wanted
        ],
        diagnostics=[diagnostic for diagnostic in projection.diagnostics if diagnostic.incident_id],
    )


def visitors_response(projection: Projection) -> VisitorsAnalytics:
    return VisitorsAnalytics(
        run_id=projection.run_id,
        camera_id=projection.camera_id,
        timeline=projection.timeline,
        cameras=projection.visitors,
        unavailable_metrics=list(UNAVAILABLE_VISITOR_METRICS),
        notes=list(VISITOR_NOTES),
    )


def overview_response(
    projection: Projection, *, run_status: str, cameras: Sequence[str]
) -> RunOverview:
    return RunOverview(
        run_id=projection.run_id,
        run_status=run_status,
        camera_id=projection.camera_id,
        available_cameras=list(cameras),
        timeline=projection.timeline,
        tables=projection.counts,
        inventory=projection.inventory,
        cleaning=projection.performance,
        visitors=projection.visitors,
        unavailable_metrics=list(UNAVAILABLE_VISITOR_METRICS),
        attention=projection.attention,
        diagnostics=projection.diagnostics,
    )
