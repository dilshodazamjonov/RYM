"""One ordered pass over a run's events, reconstructing state at a recording instant.

`replay_events` filters to `ts_ms <= as_of_ms`, sorts by `(ts_ms, event_id)` (the
backend's event order, so equal timestamps are applied in a fixed order) and feeds
`Replay.apply`. A later event can therefore never influence an earlier instant, and
replaying to an earlier `as_of_ms` (seeking backwards) rebuilds the earlier state
from scratch.

Tables
------
Each `(camera_id, table_id)` keeps its sequence of state segments. A repeated
state (same as the current one) does not start a new segment, so valid durations
are not reset. Before the first `table_state` event the table is *unobserved*:
never assumed empty. A segment's start is *observed* only when it follows a
reliable state (occupied, clear or dirty); a start at the first observation or
after `unknown` is unobserved, which keeps episodes underway at the start of the
recording or across a camera dropout out of completed-duration statistics.

Cleaning incidents
------------------
Keyed by `(camera_id, incident_id)` exactly as produced. `cleaning_opened` makes
the incident active at its own `ts_ms` (no extra delay). It then ends exactly once
(producer contract 1.1):

* `cleaning_resolved` with reason `sustained_clear_verified` - camera-verified
  clearance (`resolved`); any other reason is `unconfirmed` (ended, not verified);
* `cleaning_dismissed`, or a legacy `cleaning_resolved` whose reason is a
  dismissal reason - dirty monitoring was switched off (`dismissed`, never a
  cleaning);
* `review_needed` - guests sat down before clearing (`review`, ended; it needs a
  person's review but no longer blocks the table).

Any cleaning event after the end is kept out with a diagnostic. Table states never
open or close incidents: a clear or unknown state does not resolve anything.

Visitors
--------
Per camera only; cameras are never merged. Counts are events, not people.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from delever_visitors.domain.analytics.inventory import CameraInventory, InventoryTable
from delever_visitors.domain.analytics.models import Diagnostic, IncidentStatus
from delever_visitors.domain.event_batches import events_equivalent
from delever_visitors.domain.events import (
    DISMISSAL_REASONS,
    CashierVisitedEvent,
    CleaningDismissedEvent,
    CleaningOpenedEvent,
    CleaningResolvedEvent,
    EnteredEvent,
    Event,
    ExitedEvent,
    PotentialLocationIssueEvent,
    ReviewNeededEvent,
    TableStateEvent,
    TrackLostEvent,
    is_confirmed_clearance,
    is_dismissal,
    is_dismissal_state,
)
from delever_visitors.domain.queries import event_sort_key
from delever_visitors.domain.tables import TableState

RELIABLE_STATES: Final = frozenset({TableState.OCCUPIED, TableState.CLEAR, TableState.DIRTY})

TableKey = tuple[str, str]  # (camera_id, table_id)
IncidentKey = tuple[str, str]  # (camera_id, incident_id)


@dataclass(slots=True)
class StateSegment:
    state: TableState
    start_ms: int
    start_observed: bool
    reason: str | None = None
    # Contract 1.1, dirty segments after a departure: when the guests were last seen.
    departure_ms: int | None = None
    # Contract 1.1, occupied segments: start of the seated presence that confirmed them.
    arrival_ms: int | None = None

    @property
    def is_dismissal(self) -> bool:
        """A clear state that only means "dirty monitoring was switched off"."""
        return self.reason in DISMISSAL_REASONS


@dataclass(frozen=True, slots=True)
class DirtyEpisode:
    """The dirty episode an incident belongs to (dirty segments, possibly split by
    `unknown` segments while the camera could not see the table)."""

    classified_at_ms: int
    classified_observed: bool
    departure_ms: int | None
    # The occupied segment right before the episode (unknown gaps skipped), if any.
    occupied_since_ms: int | None = None
    occupied_since_observed: bool | None = None
    arrival_ms: int | None = None


@dataclass(slots=True)
class TableTrack:
    camera_id: str
    table_id: str
    in_inventory: bool = False
    excluded: bool = False
    zone: str | None = None
    seat_count: int | None = None
    segments: list[StateSegment] = field(default_factory=list)
    latest_event_id: str | None = None
    latest_reason: str | None = None
    confidence: float | None = None
    location_issue: PotentialLocationIssueEvent | None = None
    # Monitoring settings: the inventory's monitor_dirty, and when the producer
    # reported dirty monitoring switched off at runtime (contract 1.1 / legacy reason).
    monitor_dirty: bool = True
    dirty_monitoring_disabled_at_ms: int | None = None
    inventory_entry: InventoryTable | None = None

    @property
    def current(self) -> StateSegment | None:
        return self.segments[-1] if self.segments else None

    @property
    def current_state(self) -> TableState:
        current = self.current
        return TableState.UNKNOWN if current is None else current.state

    def segment_at(self, ts_ms: int) -> StateSegment | None:
        """The segment covering `ts_ms` (the last one starting at or before it)."""
        found: StateSegment | None = None
        for segment in self.segments:
            if segment.start_ms > ts_ms:
                break
            found = segment
        return found

    def dirty_episode(self, ts_ms: int) -> DirtyEpisode | None:
        """The dirty episode covering `ts_ms`, if the table is dirty (or unseen while
        dirty) then.

        Walks back over dirty and unknown segments to the first dirty one: a camera
        dropout during the episode does not restart it. Returns None when the
        covering segment is neither dirty nor an unknown gap inside a dirty episode.
        """
        index = -1
        for i, segment in enumerate(self.segments):
            if segment.start_ms > ts_ms:
                break
            index = i
        first_dirty: StateSegment | None = None
        while index >= 0:
            segment = self.segments[index]
            if segment.state is TableState.DIRTY:
                first_dirty = segment
            elif segment.state is not TableState.UNKNOWN:
                break
            index -= 1
        if first_dirty is None:
            return None
        occupied = (
            self.segments[index]
            if index >= 0 and self.segments[index].state is TableState.OCCUPIED
            else None
        )
        return DirtyEpisode(
            classified_at_ms=first_dirty.start_ms,
            classified_observed=first_dirty.start_observed,
            departure_ms=first_dirty.departure_ms,
            occupied_since_ms=occupied.start_ms if occupied else None,
            occupied_since_observed=occupied.start_observed if occupied else None,
            arrival_ms=occupied.arrival_ms if occupied else None,
        )

    def unknown_ms_between(self, start_ms: int, end_ms: int) -> int:
        """Time in `unknown` within [start_ms, end_ms) (the camera could not see the table)."""
        total = 0
        for i, segment in enumerate(self.segments):
            if segment.state is not TableState.UNKNOWN:
                continue
            seg_end = self.segments[i + 1].start_ms if i + 1 < len(self.segments) else end_ms
            total += max(0, min(seg_end, end_ms) - max(segment.start_ms, start_ms))
        return total


@dataclass(slots=True)
class IncidentTrack:
    camera_id: str
    incident_id: str
    table_id: str
    first_ts_ms: int
    opened: CleaningOpenedEvent | None = None
    review: ReviewNeededEvent | None = None
    resolved: CleaningResolvedEvent | None = None
    # cleaning_resolved without the sustained_clear_verified reason (not a confirmation).
    unconfirmed: CleaningResolvedEvent | None = None
    # cleaning_dismissed, or a legacy cleaning_resolved with a dismissal reason.
    dismissed: CleaningDismissedEvent | CleaningResolvedEvent | None = None
    codes: list[str] = field(default_factory=list)

    @property
    def status(self) -> IncidentStatus:
        if self.resolved is not None:
            return "resolved"
        if self.dismissed is not None:
            return "dismissed"
        if self.unconfirmed is not None:
            return "unconfirmed"
        if self.review is not None:
            return "review"
        return "open"

    @property
    def active(self) -> bool:
        """Only an open incident is active; every outcome ends it."""
        return self.status == "open"

    @property
    def ending(
        self,
    ) -> CleaningResolvedEvent | CleaningDismissedEvent | ReviewNeededEvent | None:
        return self.resolved or self.dismissed or self.unconfirmed or self.review

    def add_code(self, code: str) -> None:
        if code not in self.codes:
            self.codes.append(code)


@dataclass(slots=True)
class CameraVisitors:
    camera_id: str
    entries: int = 0
    exits: int = 0
    cashier_visits: int = 0
    track_lost: int = 0
    gates: dict[str | None, list[int]] = field(default_factory=dict)  # zone -> [entries, exits]
    counter_events: dict[str | None, int] = field(default_factory=dict)
    counter_tracks: dict[str | None, set[str]] = field(default_factory=dict)
    cashier_tracks: set[str] = field(default_factory=set)
    first_event_ms: int | None = None
    latest_event_ms: int | None = None


@dataclass(frozen=True, slots=True)
class StateCounts:
    occupied: int
    clear: int
    available: int
    dirty: int
    unknown: int
    never_observed: int
    requiring_attention: int
    monitored: int
    excluded: int
    active_incidents: int


class Replay:
    """Mutable replay state. Events must be applied in `(ts_ms, event_id)` order."""

    def __init__(self, inventories: Mapping[str, CameraInventory]) -> None:
        self.tables: dict[TableKey, TableTrack] = {}
        self.incidents: dict[IncidentKey, IncidentTrack] = {}
        self.visitors: dict[str, CameraVisitors] = {}
        self.diagnostics: list[Diagnostic] = []
        self.event_count = 0
        self._seen: dict[str, Event] = {}
        self._position: tuple[int, str] | None = None
        for camera_id, inventory in inventories.items():
            for entry in inventory.tables:
                self.tables[(camera_id, entry.table_id)] = TableTrack(
                    camera_id=camera_id,
                    table_id=entry.table_id,
                    in_inventory=True,
                    excluded=entry.excluded,
                    zone=entry.zone,
                    seat_count=entry.seat_count,
                    monitor_dirty=entry.monitor_dirty,
                    inventory_entry=entry,
                )

    # --- Applying events -----------------------------------------------------------

    def apply(self, event: Event) -> None:
        key = event_sort_key(event)
        previous = self._seen.get(event.event_id)
        if previous is not None:
            if not events_equivalent(previous, event):
                self._diagnose(
                    "conflicting_duplicate_event",
                    "an event_id was seen twice with different content; the first is kept",
                    camera_id=event.camera_id,
                    event_ids=[event.event_id],
                )
            return
        if self._position is not None and key < self._position:
            raise ValueError("events must be applied in (ts_ms, event_id) order")
        self._position = key
        self._seen[event.event_id] = event
        self.event_count += 1

        match event:
            case TableStateEvent():
                self._apply_table_state(event)
            case (
                CleaningOpenedEvent()
                | ReviewNeededEvent()
                | CleaningResolvedEvent()
                | CleaningDismissedEvent()
            ):
                self._apply_incident(event)
            case EnteredEvent() | ExitedEvent() | CashierVisitedEvent() | TrackLostEvent():
                self._apply_visitor(event)
            case PotentialLocationIssueEvent():
                self._table(event.camera_id, event.table_id).location_issue = event

    def _table(self, camera_id: str, table_id: str) -> TableTrack:
        key = (camera_id, table_id)
        track = self.tables.get(key)
        if track is None:
            track = TableTrack(camera_id=camera_id, table_id=table_id)
            self.tables[key] = track
        return track

    def _apply_table_state(self, event: TableStateEvent) -> None:
        track = self._table(event.camera_id, event.table_id)
        current = track.current
        if (
            event.prev_state is not None
            and current is not None
            and event.prev_state is not current.state
        ):
            self._diagnose(
                "prev_state_mismatch",
                f"prev_state {event.prev_state.value!r} differs from the last stored state "
                f"{current.state.value!r}; the event's state is applied",
                camera_id=event.camera_id,
                table_id=event.table_id,
                event_ids=[event.event_id],
            )
        if current is None or current.state is not event.state:
            observed = current is not None and current.state in RELIABLE_STATES
            track.segments.append(
                StateSegment(
                    event.state,
                    event.ts_ms,
                    observed,
                    event.reason,
                    event.departure_ms,
                    event.arrival_ms,
                )
            )
        if is_dismissal_state(event):
            track.dirty_monitoring_disabled_at_ms = event.ts_ms
        track.latest_event_id = event.event_id
        track.latest_reason = event.reason
        track.confidence = event.confidence

    def _apply_incident(
        self,
        event: CleaningOpenedEvent
        | ReviewNeededEvent
        | CleaningResolvedEvent
        | CleaningDismissedEvent,
    ) -> None:
        key = (event.camera_id, event.incident_id)
        incident = self.incidents.get(key)
        if incident is None:
            incident = IncidentTrack(
                camera_id=event.camera_id,
                incident_id=event.incident_id,
                table_id=event.table_id,
                first_ts_ms=event.ts_ms,
            )
            self.incidents[key] = incident
            self._table(event.camera_id, event.table_id)
        elif event.table_id != incident.table_id:
            incident.add_code("incident_table_mismatch")
            self._diagnose(
                "incident_table_mismatch",
                f"event names table {event.table_id!r}, the incident belongs to "
                f"{incident.table_id!r}; the first table is kept",
                camera_id=event.camera_id,
                table_id=incident.table_id,
                incident_id=event.incident_id,
                event_ids=[event.event_id],
            )

        if is_dismissal(event):
            self._table(
                event.camera_id, event.table_id
            ).dirty_monitoring_disabled_at_ms = event.ts_ms

        if incident.status != "open":
            code, word = {
                "resolved": ("event_after_resolution", "resolved"),
                "dismissed": ("event_after_dismissal", "dismissed (monitoring disabled)"),
                "review": ("event_after_review", "ended by review_needed"),
                "unconfirmed": ("event_after_resolution", "closed without confirmation"),
            }[incident.status]
            if isinstance(event, ReviewNeededEvent) and incident.status == "review":
                code = "repeated_review_event"
            incident.add_code(code)
            self._diagnose(
                code,
                f"{event.type} after the incident was {word}; the first outcome is kept",
                camera_id=event.camera_id,
                table_id=incident.table_id,
                incident_id=event.incident_id,
                event_ids=[event.event_id],
            )
            return

        match event:
            case CleaningOpenedEvent():
                if incident.opened is not None:
                    self._repeated(incident, "repeated_opening_event", event)
                    return
                incident.opened = event
            case ReviewNeededEvent():
                incident.review = event
            case CleaningResolvedEvent() if is_dismissal(event):
                incident.add_code("legacy_dismissal_as_resolution")
                incident.dismissed = event
            case CleaningResolvedEvent() if is_confirmed_clearance(event):
                incident.resolved = event
            case CleaningResolvedEvent():
                incident.add_code("resolution_without_confirmed_reason")
                incident.unconfirmed = event
            case CleaningDismissedEvent():
                incident.dismissed = event

    def _repeated(self, incident: IncidentTrack, code: str, event: Event) -> None:
        incident.add_code(code)
        self._diagnose(
            code,
            f"another {event.type} for the same incident; the first one is kept",
            camera_id=incident.camera_id,
            table_id=incident.table_id,
            incident_id=incident.incident_id,
            event_ids=[event.event_id],
        )

    def _apply_visitor(
        self, event: EnteredEvent | ExitedEvent | CashierVisitedEvent | TrackLostEvent
    ) -> None:
        camera = self.visitors.get(event.camera_id)
        if camera is None:
            camera = CameraVisitors(camera_id=event.camera_id)
            self.visitors[event.camera_id] = camera
        if camera.first_event_ms is None:
            camera.first_event_ms = event.ts_ms
        camera.latest_event_ms = event.ts_ms
        match event:
            case EnteredEvent():
                camera.entries += 1
                camera.gates.setdefault(event.zone_id, [0, 0])[0] += 1
            case ExitedEvent():
                camera.exits += 1
                camera.gates.setdefault(event.zone_id, [0, 0])[1] += 1
            case CashierVisitedEvent():
                camera.cashier_visits += 1
                camera.cashier_tracks.add(event.track_id)
                camera.counter_events[event.zone_id] = (
                    camera.counter_events.get(event.zone_id, 0) + 1
                )
                camera.counter_tracks.setdefault(event.zone_id, set()).add(event.track_id)
            case TrackLostEvent():
                camera.track_lost += 1

    def _diagnose(
        self,
        code: str,
        detail: str,
        *,
        camera_id: str | None = None,
        table_id: str | None = None,
        incident_id: str | None = None,
        event_ids: list[str] | None = None,
    ) -> None:
        self.diagnostics.append(
            Diagnostic(
                code=code,
                camera_id=camera_id,
                table_id=table_id,
                incident_id=incident_id,
                event_ids=event_ids or [],
                detail=detail,
            )
        )

    # --- Current state -----------------------------------------------------------------

    def active_incidents_by_table(self) -> dict[TableKey, list[IncidentTrack]]:
        active: dict[TableKey, list[IncidentTrack]] = {}
        for incident in self.incidents.values():
            if incident.active:
                active.setdefault((incident.camera_id, incident.table_id), []).append(incident)
        return active

    def state_counts(self) -> StateCounts:
        """Table and incident counts at the instant of the last applied event."""
        active = self.active_incidents_by_table()
        counts = dict.fromkeys(TableState, 0)
        available = never_observed = attention = excluded = 0
        for key, track in self.tables.items():
            if track.excluded:
                excluded += 1
                continue
            state = track.current_state
            counts[state] += 1
            if track.current is None:
                never_observed += 1
            has_incident = key in active
            if state is TableState.CLEAR and not has_incident:
                available += 1
            if state is TableState.DIRTY or has_incident:
                attention += 1
        return StateCounts(
            occupied=counts[TableState.OCCUPIED],
            clear=counts[TableState.CLEAR],
            available=available,
            dirty=counts[TableState.DIRTY],
            unknown=counts[TableState.UNKNOWN],
            never_observed=never_observed,
            requiring_attention=attention,
            monitored=sum(counts.values()),
            excluded=excluded,
            active_incidents=sum(len(items) for items in active.values()),
        )


def scoped_events(
    events: Iterable[Event], *, as_of_ms: int, camera_id: str | None = None
) -> list[Event]:
    """Events at or before `as_of_ms` (and of `camera_id`), in `(ts_ms, event_id)` order."""
    selected = [
        event
        for event in events
        if event.ts_ms <= as_of_ms and (camera_id is None or event.camera_id == camera_id)
    ]
    selected.sort(key=event_sort_key)
    return selected


def scoped_inventories(
    inventories: Mapping[str, CameraInventory], camera_id: str | None
) -> dict[str, CameraInventory]:
    if camera_id is None:
        return dict(inventories)
    return {camera_id: inventories[camera_id]} if camera_id in inventories else {}


def replay_events(
    events: Iterable[Event],
    *,
    as_of_ms: int,
    inventories: Mapping[str, CameraInventory],
    camera_id: str | None = None,
) -> Replay:
    """Replay every event of the scope up to and including `as_of_ms`."""
    replay = Replay(scoped_inventories(inventories, camera_id))
    for event in scoped_events(events, as_of_ms=as_of_ms, camera_id=camera_id):
        replay.apply(event)
    return replay
