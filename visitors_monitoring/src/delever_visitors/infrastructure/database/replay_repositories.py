"""SQL for replay sessions and incident actions (Stage 5B.2). Never commits."""

import uuid
from typing import Any

from sqlalchemy import Insert, Select, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.domain.actions import ActionRequest, IncidentAction, ReplaySession
from delever_visitors.domain.events import Event, TableStateEvent
from delever_visitors.domain.tables import TableState
from delever_visitors.infrastructure.database.event_mapping import EVENT_ROW_COLUMNS, event_from_row
from delever_visitors.infrastructure.database.models import (
    INCIDENT_ACTIONS,
    OPERATIONAL_EVENTS,
    REPLAY_SESSIONS,
)

_ACTION_COLUMNS = (
    "action_id",
    "session_id",
    "run_id",
    "camera_id",
    "incident_id",
    "table_id",
    "action_type",
    "actor_id",
    "actor_verified",
    "recording_ts_ms",
    "idempotency_key",
    "note",
    "created_at",
    "verification_grace_ms",
)


def _session(row: RowMapping) -> ReplaySession:
    return ReplaySession.model_validate(dict(row))


def _action(row: RowMapping) -> IncidentAction:
    return IncidentAction.model_validate({name: row[name] for name in _ACTION_COLUMNS})


def build_session_insert(session_id: str, run_id: str, label: str | None) -> Insert:
    table = REPLAY_SESSIONS
    return (
        pg_insert(table)
        .values(session_id=session_id, run_id=run_id, label=label)
        .on_conflict_do_nothing(index_elements=[table.c.session_id])
        .returning(*table.c)
    )


def build_session_select(session_id: str, *, lock: bool = False) -> Select[Any]:
    statement = select(*REPLAY_SESSIONS.c).where(REPLAY_SESSIONS.c.session_id == session_id)
    return statement.with_for_update() if lock else statement


def build_actions_select(
    session_id: str, *, camera_id: str | None = None, incident_id: str | None = None
) -> Select[Any]:
    actions = INCIDENT_ACTIONS
    statement = select(*actions.c).where(actions.c.session_id == session_id)
    if camera_id is not None:
        statement = statement.where(actions.c.camera_id == camera_id)
    if incident_id is not None:
        statement = statement.where(actions.c.incident_id == incident_id)
    return statement.order_by(actions.c.recording_ts_ms, actions.c.created_at, actions.c.action_id)


class ReplayRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_session(
        self, session_id: str, run_id: str, label: str | None
    ) -> ReplaySession | None:
        """Insert a session; None when the session_id already exists."""
        result = await self._session.execute(build_session_insert(session_id, run_id, label))
        row = result.mappings().one_or_none()
        return None if row is None else _session(row)

    async def get_session(self, session_id: str, *, lock: bool = False) -> ReplaySession | None:
        """`lock=True` serialises every action of the session (SELECT ... FOR UPDATE)."""
        result = await self._session.execute(build_session_select(session_id, lock=lock))
        row = result.mappings().one_or_none()
        return None if row is None else _session(row)

    async def actions(
        self, session_id: str, *, camera_id: str | None = None, incident_id: str | None = None
    ) -> list[IncidentAction]:
        result = await self._session.execute(
            build_actions_select(session_id, camera_id=camera_id, incident_id=incident_id)
        )
        return [_action(row) for row in result.mappings()]

    async def action_by_key(
        self, session_id: str, idempotency_key: str
    ) -> tuple[IncidentAction, str] | None:
        """The stored action for a key and its request fingerprint."""
        actions = INCIDENT_ACTIONS
        result = await self._session.execute(
            select(*actions.c).where(
                actions.c.session_id == session_id, actions.c.idempotency_key == idempotency_key
            )
        )
        row = result.mappings().one_or_none()
        return None if row is None else (_action(row), str(row["request_fingerprint"]))

    async def add_action(
        self,
        *,
        run_id: str,
        incident_id: str,
        table_id: str,
        request: ActionRequest,
        fingerprint: str,
        verification_grace_ms: int | None = None,
    ) -> IncidentAction:
        values = {
            "action_id": uuid.uuid4().hex,
            "session_id": request.session_id,
            "run_id": run_id,
            "camera_id": request.camera_id,
            "incident_id": incident_id,
            "table_id": table_id,
            "action_type": request.action_type,
            "actor_id": request.actor_id,
            "actor_verified": False,
            "recording_ts_ms": request.recording_ts_ms,
            "idempotency_key": request.idempotency_key,
            "request_fingerprint": fingerprint,
            "note": request.note,
            "verification_grace_ms": verification_grace_ms,
        }
        statement = pg_insert(INCIDENT_ACTIONS).values(values).returning(*INCIDENT_ACTIONS.c)
        result = await self._session.execute(statement)
        return _action(result.mappings().one())


def build_latest_table_state_select(
    run_id: str, camera_id: str, table_id: str, to_ts_ms: int
) -> Select[Any]:
    """The table's latest `table_state` event at or before `to_ts_ms` (Stage 7)."""
    events = OPERATIONAL_EVENTS
    return (
        select(*(events.c[name] for name in EVENT_ROW_COLUMNS))
        .where(
            events.c.run_id == run_id,
            events.c.camera_id == camera_id,
            events.c.table_id == table_id,
            events.c.type == "table_state",
            events.c.ts_ms <= to_ts_ms,
        )
        .order_by(events.c.ts_ms.desc(), events.c.event_id.desc())
        .limit(1)
    )


async def latest_table_state(
    session: AsyncSession, run_id: str, camera_id: str, table_id: str, to_ts_ms: int
) -> Event | None:
    result = await session.execute(
        build_latest_table_state_select(run_id, camera_id, table_id, to_ts_ms)
    )
    row = result.mappings().one_or_none()
    return None if row is None else event_from_row(row)


def build_table_state_history_select(
    run_id: str, camera_id: str, table_id: str, to_ts_ms: int
) -> Select[Any]:
    """The table's `table_state` events at or before `to_ts_ms`, in order (8B.1)."""
    events = OPERATIONAL_EVENTS
    return (
        select(*(events.c[name] for name in EVENT_ROW_COLUMNS))
        .where(
            events.c.run_id == run_id,
            events.c.camera_id == camera_id,
            events.c.table_id == table_id,
            events.c.type == "table_state",
            events.c.ts_ms <= to_ts_ms,
        )
        .order_by(events.c.ts_ms, events.c.event_id)
    )


async def table_state_history(
    session: AsyncSession, run_id: str, camera_id: str, table_id: str, to_ts_ms: int
) -> list[tuple[int, TableState]]:
    """`(ts_ms, state)` pairs, used to tell a repeat alert (same visit) from a new request."""
    result = await session.execute(
        build_table_state_history_select(run_id, camera_id, table_id, to_ts_ms)
    )
    out: list[tuple[int, TableState]] = []
    for row in result.mappings():
        event = event_from_row(row)
        if isinstance(event, TableStateEvent):
            out.append((event.ts_ms, event.state))
    return out
