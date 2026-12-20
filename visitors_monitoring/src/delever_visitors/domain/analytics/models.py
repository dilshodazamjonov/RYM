"""Analytics response models: the frontend contract of Stage 5B.1 (docs/analytics.md).

Units
-----
* Every `*_ms` field is integer milliseconds on the run timeline (recording time),
  never wall-clock or ingestion time, and independent of playback speed.
* `*_pct` fields are percentages in [0, 100], rounded to two decimals.
* Statistics (`mean_ms`, `median_ms`) are floats rounded to one decimal.

Missing data
------------
`null` means "not measurable from the available evidence" and is never a
measured zero. Metrics that need Stage 4B analytical outputs which are not
integrated yet are listed in `unavailable_metrics` with a reason.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.tables import TableState


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- Timeline ---------------------------------------------------------------------------

TimelineEndSource = Literal["run_duration", "latest_event", "processed_coverage", "none"]
AsOfSource = Literal["requested", "run_duration", "latest_event", "processed_coverage", "none"]


class Timeline(_Model):
    """The recording instant a response describes, and how it was chosen."""

    requested_as_of_ms: int | None = Field(description="as_of_ms from the request, if any.")
    as_of_ms: int = Field(
        description="Effective evaluation instant: only events with ts_ms <= as_of_ms are used."
    )
    as_of_source: AsOfSource = Field(
        description="requested | run_duration | latest_event | none (empty timeline)."
    )
    as_of_clamped: bool = Field(
        description="True when the requested instant was after the known run duration."
    )
    timeline_start_ms: int = Field(default=0, description="Start of the recording timeline.")
    timeline_end_ms: int | None = Field(
        description="Known end of the timeline: run duration_ms, else the latest stored event."
    )
    timeline_end_source: TimelineEndSource
    limitations: list[str] = Field(default_factory=list)


# --- Diagnostics ------------------------------------------------------------------------


class Diagnostic(_Model):
    """A data-quality observation. Producer values are reported, never repaired."""

    code: str = Field(examples=["producer_open_duration_mismatch"])
    camera_id: str | None = None
    table_id: str | None = None
    incident_id: str | None = None
    event_ids: list[str] = Field(default_factory=list)
    detail: str


# --- Tables -----------------------------------------------------------------------------


class TableRef(_Model):
    camera_id: str
    table_id: str


class DurationStats(_Model):
    """Statistics over completed episodes only; open episodes are never counted as zero."""

    count: int
    mean_ms: float | None
    median_ms: float | None
    min_ms: int | None
    max_ms: int | None


class TableUtilization(_Model):
    """Time-weighted table metrics over [timeline_start_ms, as_of_ms].

    `unobserved_ms` is the time before the table's first state event; `unknown_ms`
    is time the producer reported the state as `unknown`. Neither enters
    `occupancy_pct`, whose denominator is `reliable_observed_ms`.
    """

    window_ms: int = Field(description="as_of_ms - timeline_start_ms.")
    unobserved_ms: int
    occupied_ms: int
    clear_ms: int
    dirty_ms: int
    unknown_ms: int
    reliable_observed_ms: int = Field(description="occupied_ms + clear_ms + dirty_ms.")
    occupancy_pct: float | None = Field(
        description="occupied_ms / reliable_observed_ms * 100; null without reliable time."
    )
    observation_coverage_pct: float | None = Field(
        description="reliable_observed_ms / window_ms * 100; null when window_ms is 0."
    )
    completed_occupancy_episodes: DurationStats = Field(
        description=(
            "Occupied episodes whose start and end were both observed as transitions "
            "between occupied and clear/dirty (completed dining durations)."
        )
    )
    incomplete_occupancy_episodes: int = Field(
        description=(
            "Ended occupied episodes with an unobserved start (first observation, "
            "after unknown) or an unknown end. Excluded from the statistics."
        )
    )
    current_occupancy_ms: int | None = Field(
        description="Time in the current occupied state; null unless occupied now."
    )
    current_occupancy_start_observed: bool | None = Field(
        description="False when the current episode was already underway when first seen."
    )
    dirty_to_clear: DurationStats = Field(
        description="Dirty episodes with an observed start that ended in an observed clear."
    )


class LocationIssue(_Model):
    """Latest upstream `potential_location_issue` event; a review prompt, not a finding."""

    event_id: str
    ts_ms: int
    opportunity_count: int
    selection_count: int
    reason: str | None


DirtyMonitoring = Literal["enabled", "disabled_in_config", "disabled"]


class SeatZoneView(_Model):
    seat_id: str
    polygon: list[tuple[float, float]]


class TableSnapshot(_Model):
    camera_id: str
    table_id: str
    in_inventory: bool = Field(description="Listed in the camera's validated inventory.")
    excluded: bool = Field(description="Marked excluded (reserved/closed) in the inventory.")
    zone: str | None = Field(description="From the camera inventory only; never inferred.")
    seat_count: int | None = Field(description="From the camera inventory only; never inferred.")
    observed: bool = Field(description="At least one table_state event at or before as_of_ms.")
    current_state: TableState = Field(
        description="Latest state; `unknown` when never observed or reported unknown."
    )
    state_since_ms: int | None = Field(description="ts_ms of the change into current_state.")
    state_since_observed: bool | None = Field(
        description="False when current_state started at the table's first observation."
    )
    observed_state_duration_ms: int | None = Field(
        description="as_of_ms - state_since_ms (a lower bound when state_since_observed is false)."
    )
    latest_event_id: str | None
    latest_reason: str | None
    confidence: float | None = Field(description="Confidence of the latest table_state event.")
    available: bool = Field(
        description="clear, not excluded and without an active cleaning incident."
    )
    requires_attention: bool = Field(description="dirty or with an open cleaning incident.")
    dirty_monitoring: DirtyMonitoring = Field(
        default="enabled",
        description="enabled | disabled_in_config (occupancy-only table, inventory "
        "monitor_dirty false) | disabled (the producer switched dirty monitoring off).",
    )
    dirty_monitoring_disabled_at_ms: int | None = Field(
        default=None, description="When the producer reported dirty monitoring switched off."
    )
    table_outline: list[tuple[float, float]] | None = Field(
        default=None,
        description="Tabletop polygon from the inventory, normalised image coordinates of "
        "this camera (x right, y down, origin top-left); null when not configured.",
    )
    seat_zones: list["SeatZoneView"] | None = Field(
        default=None, description="Seat polygons from the inventory (same coordinates)."
    )
    active_incident_id: str | None
    utilization: TableUtilization
    location_issue: LocationIssue | None


class TableCounts(_Model):
    """Counts over monitored (non-excluded) tables at as_of_ms.

    monitored_tables = occupied + clear + dirty + unknown; available <= clear.
    """

    monitored_tables: int
    occupied: int
    clear: int
    available: int
    dirty: int
    unknown: int
    never_observed: int = Field(description="Subset of unknown with no state event yet.")
    requiring_attention: int
    excluded_tables: int


class InventoryStatus(_Model):
    """Coverage of the camera table inventory loaded from run metadata."""

    source: Literal["run_metadata", "none"]
    cameras_with_inventory: list[str]
    cameras_with_table_events: list[str]
    configured_tables: int
    tables_not_in_inventory: list[TableRef] = Field(
        description="Tables seen in events but absent from the inventory (no zone/seats)."
    )
    configured_tables_never_observed: list[TableRef]
    complete: bool = Field(
        description=(
            "Every camera with table events has an inventory and every observed table is "
            "listed. Describes the monitored cameras only, not the whole restaurant."
        )
    )
    note: str


class TablesAnalytics(_Model):
    run_id: str
    camera_id: str | None
    timeline: Timeline
    counts: TableCounts
    inventory: InventoryStatus
    tables: list[TableSnapshot]
    diagnostics: list[Diagnostic]


# --- Cleaning incidents -------------------------------------------------------------------

IncidentStatus = Literal["open", "review", "resolved", "dismissed", "unconfirmed"]
"""open: alert raised, not ended · resolved: camera-verified clearance
(sustained_clear_verified) · review: guests sat down before clearing (ended, needs a
person's review) · dismissed: dirty monitoring was switched off (ended, nothing was
cleaned) · unconfirmed: the producer closed it with a cleaning_resolved whose reason is
not sustained_clear_verified (ended, not a camera confirmation, needs review)."""

ReviewStatus = Literal["not_requested", "requested"]


class CleaningIncident(_Model):
    """One producer incident (key: run_id, camera_id, incident_id) at as_of_ms.

    Timestamp-derived durations (`*_ms` without the `producer_` prefix) and
    producer-reported durations (`producer_*_duration_ms`, stored unchanged) are
    different measurements and are never merged.
    """

    incident_id: str
    run_id: str
    camera_id: str
    table_id: str
    status: IncidentStatus = Field(
        description="open | resolved (camera-verified clearance) | review (guests sat down "
        "before clearing; ended) | dismissed (dirty monitoring switched off; ended, not a "
        "cleaning)."
    )
    active: bool = Field(description="status is open (every outcome ends the incident).")
    camera_verified: bool = Field(
        description="True only for status resolved: the camera confirmed sustained visible "
        "clearance. A dismissal never verifies anything."
    )
    review_status: ReviewStatus
    opened_at_ms: int | None = Field(description="ts_ms of cleaning_opened; null if missing.")
    opening_event_id: str | None
    review_requested_at_ms: int | None
    resolved_at_ms: int | None = Field(
        description="ts_ms of a camera-verified cleaning_resolved (never a dismissal)."
    )
    resolution_event_id: str | None
    dismissed_at_ms: int | None = Field(
        description="ts_ms of the dismissal (cleaning_dismissed, or a legacy "
        "cleaning_resolved with a dismissal reason)."
    )
    dismissal_event_id: str | None
    dismissal_reason: str | None
    ended_at_ms: int | None = Field(
        description="When the incident ended (resolution, review or dismissal), if it did."
    )
    elapsed_since_open_ms: int | None = Field(
        description="as_of_ms - opened_at_ms while active; null when resolved or not opened."
    )
    alert_to_resolution_ms: int | None = Field(
        description="resolved_at_ms - opened_at_ms: alert to camera confirmation of a clear "
        "surface. It is not hands-on cleaning time."
    )
    departure_at_ms: int | None = Field(
        description="When the guests were last seen seated (producer departure_ms, contract "
        "1.1). Null when the producer did not report it or nobody sat at the table."
    )
    dirty_since_ms: int | None = Field(
        description="Dirty classification time: start of the table's dirty episode covering "
        "opened_at_ms (camera dropouts inside the episode do not restart it)."
    )
    dirty_start_observed: bool | None = Field(
        description="False when the dirty episode began at the table's first observation or "
        "after a camera dropout, so the true classification time is earlier."
    )
    arrival_at_ms: int | None = Field(
        description="When the guests before this incident sat down (producer arrival_ms, "
        "contract 1.1); null when not reported or not observed."
    )
    occupancy_duration_ms: int | None = Field(
        description="departure_at_ms - arrival_at_ms: how long those guests sat at the table "
        "(both producer instants required)."
    )
    dirty_duration_ms: int | None = Field(
        description="camera_clear_since_ms - departure_at_ms: how long the vacated table "
        "stayed uncleared (camera-verified incidents with both producer instants only)."
    )
    turnaround_ms: int | None = Field(
        description="resolved_at_ms - departure_at_ms: guests leave until the camera confirms "
        "the table ready (camera-verified incidents with a reported departure only)."
    )
    departure_to_dirty_ms: int | None = Field(
        description="dirty_since_ms - departure_at_ms: how long the producer waited (absence "
        "grace) before classifying the vacated table as dirty."
    )
    producer_dirty_since_ms: int | None = Field(
        description="The producer's incident start (dirty_since_ms on the cleaning events, "
        "contract 1.1), exactly as produced."
    )
    camera_clear_since_ms: int | None = Field(
        description="clear_since_ms of the resolution (contract 1.1): when the sustained "
        "clear surface was first seen. resolved_at_ms is when it was confirmed."
    )
    unobserved_ms: int | None = Field(
        description="Time the camera could not see the table (unknown) between dirty_since_ms "
        "(or opened_at_ms) and the end of the incident or as_of_ms. Intervals spanning it "
        "include time nobody could observe."
    )
    time_since_dirty_ms: int | None = Field(
        description="as_of_ms - dirty_since_ms while the incident is active."
    )
    dirty_to_open_ms: int | None = Field(description="opened_at_ms - dirty_since_ms.")
    dirty_to_resolution_ms: int | None = Field(description="resolved_at_ms - dirty_since_ms.")
    producer_open_duration_ms: int | None = Field(
        description="duration_ms of cleaning_opened, exactly as produced."
    )
    producer_resolution_duration_ms: int | None = Field(
        description="duration_ms of cleaning_resolved, exactly as produced."
    )
    producer_review_duration_ms: int | None = Field(
        description="duration_ms of the first review_needed, exactly as produced."
    )
    confidence: float | None
    reason: str | None = Field(description="Reason on cleaning_opened.")
    review_reason: str | None
    resolution_reason: str | None = Field(
        description="Reason on cleaning_resolved (null for a dismissal; see dismissal_reason)."
    )
    snapshot_path: str | None = Field(description="Evidence reference on cleaning_opened.")
    resolution_snapshot_path: str | None
    diagnostic_codes: list[str]


class IncidentRef(_Model):
    incident_id: str
    camera_id: str
    table_id: str
    status: IncidentStatus
    opened_at_ms: int
    elapsed_since_open_ms: int


class CleaningPerformance(_Model):
    """Cleaning metrics at as_of_ms. Staff acknowledgement times are not recorded."""

    incidents_total: int
    opened_incidents: int = Field(description="Incidents with an observed cleaning_opened.")
    active_incidents: int
    open_incidents: int
    review_incidents: int = Field(description="Ended by review_needed (guests sat down first).")
    resolved_incidents: int = Field(description="Camera-verified clearances only.")
    unconfirmed_incidents: int = Field(
        default=0,
        description="Closed by a cleaning_resolved without the sustained_clear_verified reason.",
    )
    dismissed_incidents: int = Field(
        default=0, description="Ended because dirty monitoring was switched off."
    )
    incidents_missing_opening: int
    alert_to_resolution: DurationStats = Field(
        description="Alert to camera confirmation, camera-verified incidents only. Not "
        "hands-on cleaning time."
    )
    oldest_active_incident: IncidentRef | None
    total_observed_dirty_ms: int = Field(description="Sum of dirty_ms over monitored tables.")
    dirty_to_clear: DurationStats = Field(
        description="Completed dirty episodes (observed start, ended by a visible clear "
        "state), all tables. A clear state caused by switching monitoring off is excluded."
    )


class IncidentsAnalytics(_Model):
    run_id: str
    camera_id: str | None
    timeline: Timeline
    status_filter: list[IncidentStatus] = Field(description="Empty means every status.")
    performance: CleaningPerformance = Field(description="Computed over all incidents in scope.")
    incidents: list[CleaningIncident]
    diagnostics: list[Diagnostic]


# --- Visitors ---------------------------------------------------------------------------


class GateCounts(_Model):
    zone_id: str | None = Field(description="Gate (entrance line) id; null if not reported.")
    entries: int
    exits: int


class CounterZoneCounts(_Model):
    zone_id: str | None
    cashier_visit_events: int
    tracks_with_cashier_visit: int


class CameraVisitorMetrics(_Model):
    """Visitor events of one camera. Cameras are never summed together.

    Counts are confirmed line crossings and observed events, not people: one
    person can produce several tracker identities.
    """

    camera_id: str
    entries: int = Field(description="Confirmed `entered` crossings at monitored gates.")
    exits: int = Field(description="Confirmed `exited` crossings at monitored gates.")
    entries_minus_exits: int = Field(
        description="Net crossings; not current occupancy (no verified initial baseline)."
    )
    cashier_visit_events: int = Field(description="Observed counter interactions; not purchases.")
    tracks_with_cashier_visit: int = Field(
        description="Distinct tracker identities with a counter interaction; not people."
    )
    track_lost_events: int = Field(description="Lost tracks; never counted as exits.")
    gates: list[GateCounts]
    counter_zones: list[CounterZoneCounts]
    first_event_ms: int | None
    latest_event_ms: int | None


class UnavailableMetric(_Model):
    metric: str
    value: None = None
    reason: str


class VisitorsAnalytics(_Model):
    run_id: str
    camera_id: str | None
    timeline: Timeline
    cameras: list[CameraVisitorMetrics]
    unavailable_metrics: list[UnavailableMetric]
    notes: list[str]


# --- Time series ------------------------------------------------------------------------


class TimeseriesBucket(_Model):
    """Counts are events with start_ms <= ts_ms < end_ms (<= for the last bucket).

    State values (`*_tables`, `active_incidents`) are evaluated at end_ms, including
    events at end_ms, exactly like a snapshot request with as_of_ms = end_ms.
    """

    start_ms: int
    end_ms: int
    end_inclusive: bool
    entries: int
    exits: int
    cashier_visits: int
    track_lost: int
    occupied_tables: int
    available_tables: int
    dirty_tables: int
    unknown_tables: int
    active_incidents: int


class TimeseriesAnalytics(_Model):
    run_id: str
    camera_id: str | None
    timeline: Timeline
    bucket_ms: int
    bucket_count: int
    buckets: list[TimeseriesBucket]


# --- Overview ---------------------------------------------------------------------------

AttentionKind = Literal["cleaning_review", "cleaning_open", "dirty_without_incident", "unknown"]


class AttentionItem(_Model):
    """An actionable item at as_of_ms, ordered by priority then age."""

    kind: AttentionKind
    camera_id: str
    table_id: str
    incident_id: str | None
    since_ms: int | None
    elapsed_ms: int | None
    message: str


class RunOverview(_Model):
    run_id: str
    run_status: str
    camera_id: str | None
    available_cameras: list[str] = Field(
        description="Cameras with stored events or an inventory in this run."
    )
    timeline: Timeline
    tables: TableCounts
    inventory: InventoryStatus
    cleaning: CleaningPerformance
    visitors: list[CameraVisitorMetrics]
    unavailable_metrics: list[UnavailableMetric]
    attention: list[AttentionItem]
    diagnostics: list[Diagnostic]
