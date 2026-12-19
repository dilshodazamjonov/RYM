"""Query filters and keyset pagination for runs and events (no database access).

Event ordering
--------------
Events are ordered by `(ts_ms, event_id)`, both ascending. `event_id` is
unique within a run, so this is a total, deterministic order that does not
depend on insertion order or on which batch delivered an event: re-importing
the same run in any order yields the same sequence. Identifiers are compared
by code point (PostgreSQL stores them with `COLLATE "C"`, i.e. byte order of
UTF-8, which is the same order), so the database and this module agree.

Pagination is keyset-based: a page continues strictly after the last
`(ts_ms, event_id)` position of the previous page. Events sharing a timestamp
are neither skipped nor repeated across pages. An event inserted later with a
position before a client's cursor is, by design, not returned to that client's
following pages.

Time filters are inclusive. `to_ts_ms` doubles as the playback position:
"all events up to and including the playhead". Filters apply to the stored
run-timeline `ts_ms` and are never scaled by playback speed.

Run ordering
------------
Runs are listed newest first by `(created_at, run_id)`, both descending.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, get_args

from delever_visitors.core.errors import InvalidQueryError
from delever_visitors.domain.events import Event
from delever_visitors.domain.runs import AnalysisRun, RunMode, RunStatus

DEFAULT_EVENT_PAGE_SIZE: Final = 200
MAX_EVENT_PAGE_SIZE: Final = 1000
DEFAULT_RUN_PAGE_SIZE: Final = 50
MAX_RUN_PAGE_SIZE: Final = 200

_MAX_IDENTIFIER_LENGTH: Final = 256


def _known_event_types() -> frozenset[str]:
    """Discriminator values of every event model in the `Event` union."""
    union = get_args(Event)[0]
    return frozenset(str(model.model_fields["type"].default) for model in get_args(union))


KNOWN_EVENT_TYPES: Final[frozenset[str]] = _known_event_types()


def _check_identifier(name: str, value: str | None) -> None:
    if value is None:
        return
    if not value or len(value) > _MAX_IDENTIFIER_LENGTH or any(ch.isspace() for ch in value):
        raise InvalidQueryError(
            f"{name} must be 1-{_MAX_IDENTIFIER_LENGTH} characters without whitespace"
        )


def _check_timestamp(name: str, value: int | None) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidQueryError(f"{name} must be a non-negative integer number of milliseconds")


def _check_limit(limit: int, maximum: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
        raise InvalidQueryError(f"limit must be an integer between 1 and {maximum}")


# --- Events ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EventPosition:
    """A point in the event order; pages continue strictly after it."""

    ts_ms: int
    event_id: str

    def __post_init__(self) -> None:
        _check_timestamp("ts_ms", self.ts_ms)
        _check_identifier("event_id", self.event_id)

    @property
    def sort_key(self) -> tuple[int, str]:
        return (self.ts_ms, self.event_id)


def event_sort_key(event: Event) -> tuple[int, str]:
    return (event.ts_ms, event.event_id)


def event_position(event: Event) -> EventPosition:
    return EventPosition(ts_ms=event.ts_ms, event_id=event.event_id)


@dataclass(frozen=True, slots=True)
class EventQuery:
    """Filters for the events of one run. Every filter that is set must match."""

    camera_id: str | None = None
    event_types: frozenset[str] = field(default_factory=frozenset)
    track_id: str | None = None
    table_id: str | None = None
    incident_id: str | None = None
    from_ts_ms: int | None = None
    to_ts_ms: int | None = None
    after: EventPosition | None = None
    limit: int = DEFAULT_EVENT_PAGE_SIZE

    def __post_init__(self) -> None:
        for name in ("camera_id", "track_id", "table_id", "incident_id"):
            _check_identifier(name, getattr(self, name))
        unknown = sorted(set(self.event_types) - KNOWN_EVENT_TYPES)
        if unknown:
            raise InvalidQueryError(f"unknown event type(s): {', '.join(unknown)}")
        _check_timestamp("from_ts_ms", self.from_ts_ms)
        _check_timestamp("to_ts_ms", self.to_ts_ms)
        if (
            self.from_ts_ms is not None
            and self.to_ts_ms is not None
            and self.from_ts_ms > self.to_ts_ms
        ):
            raise InvalidQueryError("from_ts_ms must be less than or equal to to_ts_ms")
        _check_limit(self.limit, MAX_EVENT_PAGE_SIZE)

    def matches(self, event: Event) -> bool:
        """In-memory equivalent of the SQL filter (used by tests and live consumers)."""
        if self.camera_id is not None and event.camera_id != self.camera_id:
            return False
        if self.event_types and event.type not in self.event_types:
            return False
        for name in ("track_id", "table_id", "incident_id"):
            wanted = getattr(self, name)
            if wanted is not None and getattr(event, name, None) != wanted:
                return False
        if self.from_ts_ms is not None and event.ts_ms < self.from_ts_ms:
            return False
        if self.to_ts_ms is not None and event.ts_ms > self.to_ts_ms:
            return False
        return self.after is None or event_sort_key(event) > self.after.sort_key


@dataclass(frozen=True, slots=True)
class EventPage:
    events: tuple[Event, ...]
    next_position: EventPosition | None


def make_event_page(fetched: Sequence[Event], limit: int) -> EventPage:
    """Build a page from up to `limit + 1` ordered events (the extra one signals more)."""
    if len(fetched) > limit:
        events = tuple(fetched[:limit])
        return EventPage(events=events, next_position=event_position(events[-1]))
    return EventPage(events=tuple(fetched), next_position=None)


# --- Runs -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunPosition:
    """A point in the newest-first run order; pages continue strictly after it."""

    created_at: datetime
    run_id: str

    def __post_init__(self) -> None:
        if self.created_at.tzinfo is None:
            raise InvalidQueryError("created_at must be timezone-aware")
        _check_identifier("run_id", self.run_id)

    @property
    def sort_key(self) -> tuple[datetime, str]:
        return (self.created_at, self.run_id)


def run_position(run: AnalysisRun) -> RunPosition:
    return RunPosition(created_at=run.created_at, run_id=run.run_id)


@dataclass(frozen=True, slots=True)
class RunListQuery:
    status: RunStatus | None = None
    mode: RunMode | None = None
    after: RunPosition | None = None
    limit: int = DEFAULT_RUN_PAGE_SIZE

    def __post_init__(self) -> None:
        _check_limit(self.limit, MAX_RUN_PAGE_SIZE)

    def matches(self, run: AnalysisRun) -> bool:
        """In-memory equivalent of the SQL filter (used by tests)."""
        if self.status is not None and run.status != self.status:
            return False
        if self.mode is not None and run.mode != self.mode:
            return False
        return self.after is None or (run.created_at, run.run_id) < self.after.sort_key


@dataclass(frozen=True, slots=True)
class RunPage:
    runs: tuple[AnalysisRun, ...]
    next_position: RunPosition | None


def make_run_page(fetched: Sequence[AnalysisRun], limit: int) -> RunPage:
    """Build a page from up to `limit + 1` ordered runs (the extra one signals more)."""
    if len(fetched) > limit:
        runs = tuple(fetched[:limit])
        return RunPage(runs=runs, next_position=run_position(runs[-1]))
    return RunPage(runs=tuple(fetched), next_position=None)
