"""Versioned business-event contracts (schema 1.0).

All events share: schema_version, event_id, run_id, camera_id, ts_ms, type,
source and an optional confidence. `type` discriminates the union.

Families
--------
* Visitor events (visitor pipeline): entered, exited, cashier_visited, track_lost.
  A cashier visit never confirms a purchase; a lost track never implies a walkout.
* Table events (table pipeline, Otabek): table_state, cleaning_opened,
  cleaning_resolved, review_needed. Field optionality follows the producer
  contract in unoccupied_tables/handoff/INTEGRATION_CONTRACT.md.
* Analytics event: potential_location_issue.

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
TableEventType = Literal["table_state", "cleaning_opened", "cleaning_resolved", "review_needed"]
AnalyticsEventType = Literal["potential_location_issue"]
EventType = VisitorEventType | TableEventType | AnalyticsEventType

VISITOR_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"entered", "exited", "cashier_visited", "track_lost"}
)
TABLE_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"table_state", "cleaning_opened", "cleaning_resolved", "review_needed"}
)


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


class TableStateEvent(_TableEventBase):
    type: Literal["table_state"] = "table_state"
    state: TableState
    prev_state: TableState | None = None

    @model_validator(mode="after")
    def check_transition(self) -> Self:
        if self.prev_state is not None and self.prev_state == self.state:
            raise ValueError("prev_state must differ from state for a table_state transition")
        return self


class _CleaningEventBase(_TableEventBase):
    # Shared by opened / resolved / review_needed events of one incident.
    incident_id: Identifier
    duration_ms: DurationMs | None = None


class CleaningOpenedEvent(_CleaningEventBase):
    """Producer opened a cleaning incident after its own alert delay.

    `duration_ms` is the observed dirty time when the incident opened. The
    application must not apply a second delay to this event.
    """

    type: Literal["cleaning_opened"] = "cleaning_opened"
    duration_ms: DurationMs


class CleaningResolvedEvent(_CleaningEventBase):
    """Sustained visible clearing confirmed; `duration_ms` is the total delay."""

    type: Literal["cleaning_resolved"] = "cleaning_resolved"
    duration_ms: DurationMs


class ReviewNeededEvent(_CleaningEventBase):
    """Table reoccupied before visible clearing; the incident needs review."""

    type: Literal["review_needed"] = "review_needed"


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
    TableStateEvent | CleaningOpenedEvent | CleaningResolvedEvent | ReviewNeededEvent,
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
    | PotentialLocationIssueEvent,
    Field(discriminator="type"),
]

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
