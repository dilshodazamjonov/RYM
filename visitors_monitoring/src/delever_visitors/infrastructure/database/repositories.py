"""SQL data access for runs and events (Core statements, domain objects out).

Repositories run inside the caller's transaction and never commit, roll back
or open sessions themselves; application services own the transaction
boundaries. Statement builders are module functions so their SQL can be
unit-tested by compiling them, without a database.
"""

from collections.abc import Iterator, Sequence
from typing import Any, Final, Literal

from sqlalchemy import (
    BigInteger,
    DateTime,
    Insert,
    Select,
    String,
    Update,
    func,
    literal,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.domain.analytics.scope import CameraEventSummary
from delever_visitors.domain.events import Event
from delever_visitors.domain.queries import EventQuery, RunListQuery
from delever_visitors.domain.runs import AnalysisRun, NewRun, RunStatus, RunUpdate
from delever_visitors.infrastructure.database.event_mapping import (
    EVENT_ROW_COLUMNS,
    event_from_row,
    event_to_row,
)
from delever_visitors.infrastructure.database.models import ANALYSIS_RUNS, OPERATIONAL_EVENTS

# 11 bound parameters per event row: 500 rows stay far below PostgreSQL's
# 65 535-parameter limit.
INSERT_CHUNK_SIZE: Final = 500
LOOKUP_CHUNK_SIZE: Final = 1000

RunLock = Literal["share", "update"]

_RUN_COLUMNS: Final = (
    "run_id",
    "mode",
    "status",
    "started_at_utc",
    "duration_ms",
    "metadata",
    "created_at",
    "updated_at",
)


def _chunks[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _run_from_row(row: RowMapping) -> AnalysisRun:
    return AnalysisRun.model_validate(dict(row))


# --- Statement builders -------------------------------------------------------------


def build_run_select(run_id: str, *, lock: RunLock | None = None) -> Select[Any]:
    """Select one run. `share` blocks status changes; `update` serialises them."""
    runs = ANALYSIS_RUNS
    statement = select(*(runs.c[name] for name in _RUN_COLUMNS)).where(runs.c.run_id == run_id)
    if lock == "share":
        statement = statement.with_for_update(read=True)
    elif lock == "update":
        statement = statement.with_for_update()
    return statement


def build_run_insert(new_run: NewRun) -> Insert:
    """INSERT ... ON CONFLICT DO NOTHING RETURNING: no row returned means it exists."""
    runs = ANALYSIS_RUNS
    values = {
        "run_id": new_run.run_id,
        "mode": new_run.mode.value,
        "status": RunStatus.CREATED.value,
        "started_at_utc": new_run.started_at_utc,
        "duration_ms": new_run.duration_ms,
        "metadata": new_run.metadata,
    }
    return (
        pg_insert(runs)
        .values(values)
        .on_conflict_do_nothing(index_elements=[runs.c.run_id])
        .returning(*(runs.c[name] for name in _RUN_COLUMNS))
    )


def build_run_update(run_id: str, changes: RunUpdate) -> Update:
    """UPDATE the changed lifecycle fields and refresh `updated_at`."""
    runs = ANALYSIS_RUNS
    values: dict[str, Any] = {"updated_at": func.now()}
    if changes.status is not None:
        values["status"] = changes.status.value
    if changes.started_at_utc is not None:
        values["started_at_utc"] = changes.started_at_utc
    if changes.duration_ms is not None:
        values["duration_ms"] = changes.duration_ms
    return (
        update(runs)
        .where(runs.c.run_id == run_id)
        .values(values)
        .returning(*(runs.c[name] for name in _RUN_COLUMNS))
    )


def build_run_list_select(query: RunListQuery) -> Select[Any]:
    """Newest-first keyset page; fetches `limit + 1` rows to detect a next page."""
    runs = ANALYSIS_RUNS
    statement = select(*(runs.c[name] for name in _RUN_COLUMNS))
    if query.status is not None:
        statement = statement.where(runs.c.status == query.status.value)
    if query.mode is not None:
        statement = statement.where(runs.c.mode == query.mode.value)
    if query.after is not None:
        statement = statement.where(
            tuple_(runs.c.created_at, runs.c.run_id)
            < tuple_(
                literal(query.after.created_at, DateTime(timezone=True)),
                literal(query.after.run_id, String()),
            )
        )
    ordered = statement.order_by(runs.c.created_at.desc(), runs.c.run_id.desc())
    return ordered.limit(query.limit + 1)


def build_event_insert(rows: Sequence[dict[str, Any]]) -> Insert:
    """Multi-row INSERT that skips existing (run_id, event_id) keys.

    RETURNING lists only the event_ids this statement actually inserted.
    Concurrent transactions inserting the same key wait for each other on the
    primary key, so the database, not an application-side check, decides.
    """
    events = OPERATIONAL_EVENTS
    return (
        pg_insert(events)
        .values(list(rows))
        .on_conflict_do_nothing(index_elements=[events.c.run_id, events.c.event_id])
        .returning(events.c.event_id)
    )


def build_events_by_id_select(run_id: str, event_ids: Sequence[str]) -> Select[Any]:
    events = OPERATIONAL_EVENTS
    return select(*(events.c[name] for name in EVENT_ROW_COLUMNS)).where(
        events.c.run_id == run_id, events.c.event_id.in_(list(event_ids))
    )


def build_event_query_select(run_id: str, query: EventQuery) -> Select[Any]:
    """Filtered events in (ts_ms, event_id) order; fetches `limit + 1` rows."""
    events = OPERATIONAL_EVENTS
    statement = select(*(events.c[name] for name in EVENT_ROW_COLUMNS)).where(
        events.c.run_id == run_id
    )
    if query.camera_id is not None:
        statement = statement.where(events.c.camera_id == query.camera_id)
    if query.event_types:
        statement = statement.where(events.c.type.in_(sorted(query.event_types)))
    if query.track_id is not None:
        statement = statement.where(events.c.track_id == query.track_id)
    if query.table_id is not None:
        statement = statement.where(events.c.table_id == query.table_id)
    if query.incident_id is not None:
        statement = statement.where(events.c.incident_id == query.incident_id)
    if query.from_ts_ms is not None:
        statement = statement.where(events.c.ts_ms >= query.from_ts_ms)
    if query.to_ts_ms is not None:
        statement = statement.where(events.c.ts_ms <= query.to_ts_ms)
    if query.after is not None:
        statement = statement.where(
            tuple_(events.c.ts_ms, events.c.event_id)
            > tuple_(
                literal(query.after.ts_ms, BigInteger()),
                literal(query.after.event_id, String()),
            )
        )
    return statement.order_by(events.c.ts_ms, events.c.event_id).limit(query.limit + 1)


def build_analytics_events_select(
    run_id: str, *, camera_id: str | None, to_ts_ms: int, limit: int
) -> Select[Any]:
    """Every event of the scope up to and including `to_ts_ms`, in (ts_ms, event_id) order.

    Not paginated: analytics must see every relevant event. Fetches `limit + 1`
    rows so the caller can refuse an oversized scope instead of truncating it.
    """
    events = OPERATIONAL_EVENTS
    statement = select(*(events.c[name] for name in EVENT_ROW_COLUMNS)).where(
        events.c.run_id == run_id, events.c.ts_ms <= to_ts_ms
    )
    if camera_id is not None:
        statement = statement.where(events.c.camera_id == camera_id)
    return statement.order_by(events.c.ts_ms, events.c.event_id).limit(limit + 1)


def build_camera_summary_select(run_id: str) -> Select[Any]:
    """Per-camera event count and first/latest ts_ms of one run."""
    events = OPERATIONAL_EVENTS
    columns: list[Any] = [
        events.c.camera_id,
        func.count().label("event_count"),
        func.min(events.c.ts_ms).label("first_ts_ms"),
        func.max(events.c.ts_ms).label("latest_ts_ms"),
    ]
    return (
        select(*columns)
        .where(events.c.run_id == run_id)
        .group_by(events.c.camera_id)
        .order_by(events.c.camera_id)
    )


# --- Repositories ---------------------------------------------------------------------


class RunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, new_run: NewRun) -> AnalysisRun | None:
        """Insert a `created` run; return None when the run_id already exists."""
        result = await self._session.execute(build_run_insert(new_run))
        row = result.mappings().one_or_none()
        return None if row is None else _run_from_row(row)

    async def get(self, run_id: str, *, lock: RunLock | None = None) -> AnalysisRun | None:
        result = await self._session.execute(build_run_select(run_id, lock=lock))
        row = result.mappings().one_or_none()
        return None if row is None else _run_from_row(row)

    async def list_page(self, query: RunListQuery) -> list[AnalysisRun]:
        """Up to `query.limit + 1` runs, newest first."""
        result = await self._session.execute(build_run_list_select(query))
        return [_run_from_row(row) for row in result.mappings()]

    async def update(self, run_id: str, changes: RunUpdate) -> AnalysisRun:
        result = await self._session.execute(build_run_update(run_id, changes))
        return _run_from_row(result.mappings().one())

    async def add_camera_metadata(
        self, run_id: str, additions: dict[str, dict[str, Any]]
    ) -> AnalysisRun:
        """Append-only metadata for a camera the run does not describe yet (Stage 8B).

        `additions` maps a top-level metadata key (e.g. `camera_inventory`) to
        `{camera_id: entry}`. Existing keys are never replaced: an entry for a camera that
        is already present must be identical, otherwise `ValueError`. Runs metadata stays
        immutable for every value already stored. The run row is locked for the update.
        """
        run = await self.get(run_id, lock="update")
        if run is None:
            raise LookupError(run_id)
        metadata: dict[str, Any] = dict(run.metadata)
        changed = False
        for key, per_camera in additions.items():
            current = metadata.get(key)
            merged: dict[str, Any] = dict(current) if isinstance(current, dict) else {}
            if current is not None and not isinstance(current, dict):
                raise ValueError(f"run metadata {key!r} is not an object")
            for camera_id, entry in per_camera.items():
                if camera_id in merged:
                    if merged[camera_id] != entry:
                        raise ValueError(f"run metadata {key!r} already describes {camera_id!r}")
                    continue
                merged[camera_id] = entry
                changed = True
            metadata[key] = merged
        if not changed:
            return run
        result = await self._session.execute(
            update(ANALYSIS_RUNS)
            .where(ANALYSIS_RUNS.c.run_id == run_id)
            .values(metadata=metadata, updated_at=func.now())
            .returning(*(ANALYSIS_RUNS.c[name] for name in _RUN_COLUMNS))
        )
        return _run_from_row(result.mappings().one())


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_new(self, events: Sequence[Event]) -> set[str]:
        """Insert events whose (run_id, event_id) is not stored yet; return inserted ids.

        Rows keep the caller's order (sorted by event_id for deadlock-free
        concurrent batches). All chunks belong to the caller's transaction.
        """
        inserted: set[str] = set()
        rows = [event_to_row(event) for event in events]
        for chunk in _chunks(rows, INSERT_CHUNK_SIZE):
            result = await self._session.execute(build_event_insert(chunk))
            inserted.update(str(event_id) for event_id in result.scalars())
        return inserted

    async def get_by_ids(self, run_id: str, event_ids: Sequence[str]) -> dict[str, Event]:
        found: dict[str, Event] = {}
        for chunk in _chunks(event_ids, LOOKUP_CHUNK_SIZE):
            result = await self._session.execute(build_events_by_id_select(run_id, chunk))
            for row in result.mappings():
                event = event_from_row(row)
                found[event.event_id] = event
        return found

    async def query(self, run_id: str, query: EventQuery) -> list[Event]:
        """Up to `query.limit + 1` matching events in (ts_ms, event_id) order."""
        result = await self._session.execute(build_event_query_select(run_id, query))
        return [event_from_row(row) for row in result.mappings()]

    async def list_for_analytics(
        self, run_id: str, *, camera_id: str | None, to_ts_ms: int, limit: int
    ) -> list[Event]:
        """Up to `limit + 1` events of the scope in (ts_ms, event_id) order (one query)."""
        statement = build_analytics_events_select(
            run_id, camera_id=camera_id, to_ts_ms=to_ts_ms, limit=limit
        )
        result = await self._session.execute(statement)
        return [event_from_row(row) for row in result.mappings()]

    async def camera_summaries(self, run_id: str) -> list[CameraEventSummary]:
        result = await self._session.execute(build_camera_summary_select(run_id))
        return [
            CameraEventSummary(
                camera_id=str(row["camera_id"]),
                event_count=int(row["event_count"]),
                first_ts_ms=int(row["first_ts_ms"]),
                latest_ts_ms=int(row["latest_ts_ms"]),
            )
            for row in result.mappings()
        ]
