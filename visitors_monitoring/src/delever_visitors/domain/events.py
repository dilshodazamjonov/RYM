"""Versioned business-event contracts (schema 1.0).

All events share: schema_version, event_id, run_id, camera_id, ts_ms, type,
source and an optional confidence. `type` discriminates the union.

Families
--------
* Visitor events (visitor pipeline): entered, exited, cashier_visited, track_lost.
  A cashier visit never confirms a purchase; a lost track never implies a walkout.
* Table events (table pipeline, Otabek): table_state, cleaning_opened,
  cleaning_resolved, review_needed and (producer contract 1.1)
  cleaning_dismissed. Field optionality follows the producer contract in
  unoccupied_tables/handoff/INTEGRATION_CONTRACT.md and docs/table_contract.md.
* Analytics event: potential_location_issue.

Cleaning outcomes (contract 1.1)
--------------------------------
An incident ends in exactly one of three ways:

* `cleaning_resolved` with reason `sustained_clear_verified` - sustained visible
  clearance confirmed by the camera. This is the only outcome that counts as camera
  verification. A `cleaning_resolved` with any other (or no) reason is *unconfirmed*:
  the producer closed the incident without stating the verified clearance rule, so
  it ends the incident but is never reported as a camera confirmation.
* `cleaning_dismissed` - dirty monitoring was switched off while the incident was
  open. Nobody cleaned anything; it never counts as a cleaning or verification.
  Producers older than 1.1 emitted this as `cleaning_resolved` with a reason in
  `DISMISSAL_REASONS`; `is_dismissal` classifies both forms the same way.
* `review_needed` - guests sat down before the table was visibly cleared. The
  incident ends and needs a person to review it.

Optional timing fields (contract 1.1, all run-timeline milliseconds, never after
`ts_ms`): `departure_ms` on the `dirty` table_state that follows a departure,
`dirty_since_ms` on every cleaning event (the producer's incident start) and
`clear_since_ms` on `cleaning_resolved` (start of the sustained clear interval).
Older producers omit them; consumers then report those instants as unknown.

Time semantics
--------------
`ts_ms` is integer milliseconds on the *run timeline*:

* recorded footage - milliseconds from the start of the recording (video
  position). It does not depend on playback speed: the same frame yields the
  same `ts_ms` at 1x, 2x, 5x or 10x;
* live camera - milliseconds of monotonic elapsed time since the run started
  (never derived from the wall clock, which can jump).

UTC wall-clock time is not stored on events. For a live run it is derived as
`run.started_at_utc + ts_ms`. Database ingestion time is a separate column
recorded by the backend (Stage 2) and never replaces `ts_ms`.

Identity and deduplication
--------------------------
`event_id` is produced deterministically by the event producer and is unique
within a run. `(run_id, event_id)` is the persistence deduplication key, so
importing or replaying the same run twice inserts nothing new. Incoming IDs are
always preserved; consumers never generate replacement IDs.

Business events never contain image arrays, tensors or frames: evidence is
referenced by `snapshot_path` only. High-frequency per-frame observations live
in `domain.observations`, not here.
"""

from enum import StrEnum
from typing import Annotated, ClassVar, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from delever_visitors.domain.primitives import (
    Confidence,
    DurationMs,
    Identifier,
    TimestampMs,
)
from delever_visitors.domain.tables import TableState

SCHEMA_VERSION: Final = "1.0"
SchemaVersion = Literal["1.0"]

Reason = Annotated[str, StringConstraints(min_length=1, max_length=200)]
EvidencePath = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
Count = Annotated[int, Strict(), Field(ge=0)]

VisitorEventType = Literal["entered", "exited", "cashier_visited", "track_lost"]
TableEventType = Literal[
    "table_state", "cleaning_opened", "cleaning_resolved", "review_needed", "cleaning_dismissed"
]
AnalyticsEventType = Literal["potential_location_issue"]
EventType = VisitorEventType | TableEventType | AnalyticsEventType

VISITOR_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"entered", "exited", "cashier_visited", "track_lost"}
)
TABLE_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"table_state", "cleaning_opened", "cleaning_resolved", "review_needed", "cleaning_dismissed"}
)

DISMISSAL_REASONS: Final[frozenset[str]] = frozenset(
    {
        # Contract 1.1 reason on cleaning_dismissed and on the paired table_state.
        "dirty_monitoring_disabled",
        # Producer before 1.1 (unoccupied_tables e128e89): emitted as cleaning_resolved.
        "dirty_disabled_by_system",
    }
)
"""Reasons meaning "dirty monitoring was switched off", never "the table was cleaned"."""

CONFIRMED_CLEARANCE_REASON: Final = "sustained_clear_verified"
"""The producer's sustained-visible-clearance rule; the only camera confirmation."""


class EventSource(StrEnum):
    """Which producer created the event."""

    VISITOR_PIPELINE = "visitor_pipeline"
    TABLE_PIPELINE = "table_pipeline"
    ANALYTICS = "analytics"


class _EventBase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    allowed_sources: ClassVar[frozenset[EventSource]] = frozenset(EventSource)

    schema_version: SchemaVersion = SCHEMA_VERSION
    event_id: Identifier
    run_id: Identifier
    camera_id: Identifier
    ts_ms: TimestampMs
    source: EventSource
    confidence: Confidence | None = None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if self.source not in type(self).allowed_sources:
            allowed = ", ".join(sorted(type(self).allowed_sources))
            raise ValueError(f"source {self.source.value!r} not allowed; expected: {allowed}")
        return self


# --- Visitor events -----------------------------------------------------------


class _VisitorEventBase(_EventBase):
    allowed_sources: ClassVar[frozenset[EventSource]] = frozenset({EventSource.VISITOR_PIPELINE})

    source: EventSource = EventSource.VISITOR_PIPELINE
    # Anonymous tracker ID, local to one camera and one run (e.g. "P03").
    track_id: Identifier
    # Configured entrance line or zone that produced the event, when applicable.
    zone_id: Identifier | None = None


class EnteredEvent(_VisitorEventBase):
    type: Literal["entered"] = "entered"


class ExitedEvent(_VisitorEventBase):
    type: Literal["exited"] = "exited"


class CashierVisitedEvent(_VisitorEventBase):
    """The track was observed in the cashier zone. Not evidence of a purchase."""

    type: Literal["cashier_visited"] = "cashier_visited"


class TrackLostEvent(_VisitorEventBase):
    """The tracker lost the track; its visit is incomplete, not a walkout."""

    type: Literal["track_lost"] = "track_lost"


# --- Table events -------------------------------------------------------------


class _TableEventBase(_EventBase):
    allowed_sources: ClassVar[frozenset[EventSource]] = frozenset({EventSource.TABLE_PIPELINE})

    source: EventSource = EventSource.TABLE_PIPELINE
    table_id: Identifier
    reason: Reason | None = None
    # Evidence reference as written by the producer; never opened by contracts.
    snapshot_path: EvidencePath | None = None
    # Set only by the importer when an explicit camera alias mapped a legacy producer
    # camera id (e.g. "cam_g421") to the canonical one; producers never send it.
    producer_camera_id: Identifier | None = None
    # Set only by the importer's verified legacy-timeline correction (pre-1.1 producer,
    # OpenCV POS_MSEC two frames late): the producer's original ts_ms.
    producer_ts_ms: TimestampMs | None = None

    def _not_after_ts(self, name: str, value: int | None) -> None:
        if value is not None and value > self.ts_ms:
            raise ValueError(f"{name} ({value}) must not be later than ts_ms ({self.ts_ms})")


class TableStateEvent(_TableEventBase):
    type: Literal["table_state"] = "table_state"
    state: TableState
    prev_state: TableState | None = None
    # Contract 1.1, dirty states after a departure only: when the last seated guest
    # was last seen (the start of the producer's absence grace period).
    departure_ms: TimestampMs | None = None
    # Contract 1.1, occupied states only: start of the sustained seated presence that
    # confirmed the occupancy (the producer decides occupied_enter_ms later).
    arrival_ms: TimestampMs | None = None

    @model_validator(mode="after")
    def check_transition(self) -> Self:
        if self.prev_state is not None and self.prev_state == self.state:
            raise ValueError("prev_state must differ from state for a table_state transition")
        if self.departure_ms is not None and self.state is not TableState.DIRTY:
            raise ValueError("departure_ms is only allowed on a dirty table_state")
        if self.arrival_ms is not None and self.state is not TableState.OCCUPIED:
            raise ValueError("arrival_ms is only allowed on an occupied table_state")
        self._not_after_ts("departure_ms", self.departure_ms)
        self._not_after_ts("arrival_ms", self.arrival_ms)
        return self


class _CleaningEventBase(_TableEventBase):
    # Shared by opened / resolved / review_needed / dismissed events of one incident.
    incident_id: Identifier
    duration_ms: DurationMs | None = None
    # Contract 1.1: the producer's incident start (guest departure, or the first
    # observation of items on a table nobody sat at).
    dirty_since_ms: TimestampMs | None = None

    @model_validator(mode="after")
    def check_dirty_since(self) -> Self:
        self._not_after_ts("dirty_since_ms", self.dirty_since_ms)
        return self


class CleaningOpenedEvent(_CleaningEventBase):
    """Producer opened a cleaning incident after its own alert delay.

    `duration_ms` is the *observed* dirty time when the incident opened: time the
    camera could not see the table is not counted. The application must not apply a
    second delay to this event.
    """

    type: Literal["cleaning_opened"] = "cleaning_opened"
    duration_ms: DurationMs


class CleaningResolvedEvent(_CleaningEventBase):
    """Sustained visible clearance confirmed by the camera.

    `ts_ms` is when the producer *confirmed* the clearance; the clear surface was
    first seen at `clear_since_ms` (contract 1.1). `duration_ms` is
    `clear_since_ms - dirty_since_ms`: wall time on the run timeline, including any
    time the camera could not see the table. It is not hands-on cleaning time.

    A legacy event whose reason is in `DISMISSAL_REASONS` is a dismissal, not a
    clearance (see `is_dismissal`).
    """

    type: Literal["cleaning_resolved"] = "cleaning_resolved"
    duration_ms: DurationMs
    clear_since_ms: TimestampMs | None = None

    @model_validator(mode="after")
    def check_clear_since(self) -> Self:
        self._not_after_ts("clear_since_ms", self.clear_since_ms)
        if (
            self.clear_since_ms is not None
            and self.dirty_since_ms is not None
            and self.clear_since_ms < self.dirty_since_ms
        ):
            raise ValueError("clear_since_ms must not be earlier than dirty_since_ms")
        return self


class ReviewNeededEvent(_CleaningEventBase):
    """Guests sat down before the table was visibly cleared; the incident ends here.

    `duration_ms` (optional) is `ts_ms - dirty_since_ms`.
    """

    type: Literal["review_needed"] = "review_needed"


class CleaningDismissedEvent(_CleaningEventBase):
    """Contract 1.1: dirty monitoring was switched off while the incident was open.

    Ends the incident without any cleaning. `duration_ms` is `ts_ms - dirty_since_ms`.
    """

    type: Literal["cleaning_dismissed"] = "cleaning_dismissed"
    duration_ms: DurationMs


# --- Analytics events ---------------------------------------------------------


class PotentialLocationIssueEvent(_EventBase):
    """A table was repeatedly passed over among comparable available tables.

    A prompt for manager review only; it does not establish that the location
    is poor.
    """

    allowed_sources: ClassVar[frozenset[EventSource]] = frozenset(
        {EventSource.ANALYTICS, EventSource.TABLE_PIPELINE}
    )

    type: Literal["potential_location_issue"] = "potential_location_issue"
    source: EventSource = EventSource.ANALYTICS
    table_id: Identifier
    # Eligible seating choices observed; quiet periods add none.
    opportunity_count: Annotated[int, Strict(), Field(ge=1)]
    # How many of those choices selected this table.
    selection_count: Count
    reason: Reason | None = None

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        if self.selection_count > self.opportunity_count:
            raise ValueError("selection_count cannot exceed opportunity_count")
        return self


# --- Unions and helpers -------------------------------------------------------

VisitorEvent = Annotated[
    EnteredEvent | ExitedEvent | CashierVisitedEvent | TrackLostEvent,
    Field(discriminator="type"),
]
TableEvent = Annotated[
    TableStateEvent
    | CleaningOpenedEvent
    | CleaningResolvedEvent
    | ReviewNeededEvent
    | CleaningDismissedEvent,
    Field(discriminator="type"),
]
Event = Annotated[
    EnteredEvent
    | ExitedEvent
    | CashierVisitedEvent
    | TrackLostEvent
    | TableStateEvent
    | CleaningOpenedEvent
    | CleaningResolvedEvent
    | ReviewNeededEvent
    | CleaningDismissedEvent
    | PotentialLocationIssueEvent,
    Field(discriminator="type"),
]

CleaningEvent = (
    CleaningOpenedEvent | CleaningResolvedEvent | ReviewNeededEvent | CleaningDismissedEvent
)


def is_dismissal(event: object) -> bool:
    """True for a dismissal in either form: `cleaning_dismissed`, or a legacy
    `cleaning_resolved` whose reason says dirty monitoring was switched off."""
    if isinstance(event, CleaningDismissedEvent):
        return True
    return isinstance(event, CleaningResolvedEvent) and event.reason in DISMISSAL_REASONS


def is_confirmed_clearance(event: object) -> bool:
    """A camera-confirmed clearance: cleaning_resolved with reason sustained_clear_verified."""
    return isinstance(event, CleaningResolvedEvent) and event.reason == CONFIRMED_CLEARANCE_REASON


def is_dismissal_state(event: object) -> bool:
    """A `table_state` produced by switching dirty monitoring off (not a clearance)."""
    return isinstance(event, TableStateEvent) and event.reason in DISMISSAL_REASONS


EVENT_ADAPTER: Final[TypeAdapter[Event]] = TypeAdapter(Event)
TABLE_EVENT_ADAPTER: Final[TypeAdapter[TableEvent]] = TypeAdapter(TableEvent)


def parse_event(data: object) -> Event:
    """Validate a decoded JSON object (dict) into the matching event model."""
    return EVENT_ADAPTER.validate_python(data)


def parse_event_json(raw: str | bytes) -> Event:
    """Validate one JSON document into the matching event model."""
    return EVENT_ADAPTER.validate_json(raw)


def dump_event_json(event: Event) -> str:
    """Serialise an event as compact single-line JSON, omitting unset optionals."""
    return event.model_dump_json(exclude_none=True)


def deduplication_key(event: Event) -> tuple[str, str]:
    """Persistence deduplication key: (run_id, event_id)."""
    return (event.run_id, event.event_id)
