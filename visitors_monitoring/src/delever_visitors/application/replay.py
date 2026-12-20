"""Replay sessions and staff actions on cleaning incidents (Stage 5B.2).

Race safety: every action transaction first locks its replay session row
(`SELECT ... FOR UPDATE`), so all actions of a session are serialised. A competing
claim therefore always sees the committed first claim and is rejected; the unique
constraints `uq_incident_actions_once` and `uq_incident_actions_idempotency` are a
second line of defence. Reading never writes: GET requests, polling and seeking
cannot create actions.

Stage 7: `staff_completed` stores the configured camera grace period with the action;
camera verification is derived from camera events at read time (never written).

Stage 8B.1: with `camera_verification` off (the default) a completion closes the task;
an alert repeating a dirty episode already marked cleaned in the session accepts no
actions. Both are derived at read time from stored actions and camera events.
"""

import secrets
from collections.abc import Collection

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.analytics import AnalyticsService
from delever_visitors.core.errors import RunNotFoundError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.actions import (
    ActionRequest,
    ActionResult,
    CoveringCompletion,
    IdempotencyConflictError,
    IncidentAction,
    IncidentFacts,
    IncidentStaffState,
    InvalidIncidentActionError,
    ReplaySession,
    ReplaySessionConflictError,
    ReplaySessionNotFoundError,
    check_action,
    covering_completion,
    incident_facts,
    incident_state,
    request_fingerprint,
)
from delever_visitors.domain.analytics.models import IncidentStatus
from delever_visitors.domain.analytics.projection import incidents_response
from delever_visitors.domain.analytics.session_board import SessionIncidents, session_board
from delever_visitors.domain.cleaning_workflow import DEFAULT_VERIFICATION_GRACE_MS
from delever_visitors.domain.events import CleaningOpenedEvent, Event
from delever_visitors.domain.queries import EventQuery
from delever_visitors.infrastructure.database.replay_repositories import (
    ReplayRepository,
    latest_table_state,
    table_state_history,
)
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository

_logger = get_logger(__name__)
_INCIDENT_EVENT_LIMIT = 1000


class ReplayService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        verification_grace_ms: int = DEFAULT_VERIFICATION_GRACE_MS,
        camera_verification: bool = False,
    ) -> None:
        self._session = session
        self._grace_ms = verification_grace_ms
        self._camera_verification = camera_verification
        self._runs = RunRepository(session)
        self._events = EventRepository(session)
        self._replay = ReplayRepository(session)

    # --- Sessions ---------------------------------------------------------------------

    async def open_session(
        self, run_id: str, *, session_id: str | None = None, label: str | None = None
    ) -> tuple[ReplaySession, bool]:
        """Create a session (new id when none is given) or reload an existing one.

        Returns `(session, created)`. Reusing a session_id of another run is refused.
        """
        async with self._session.begin():
            if await self._runs.get(run_id) is None:
                raise RunNotFoundError(run_id)
            wanted = session_id or f"rs_{secrets.token_hex(8)}"
            created = await self._replay.add_session(wanted, run_id, label)
            if created is not None:
                _logger.info("Opened replay session %s for run %s", wanted, run_id)
                return created, True
            existing = await self._replay.get_session(wanted)
        if existing is None or existing.run_id != run_id:
            raise ReplaySessionConflictError(wanted)
        return existing, False

    async def get_session(self, run_id: str, session_id: str) -> tuple[ReplaySession, int]:
        async with self._session.begin():
            found = await self._replay.get_session(session_id)
            if found is None or found.run_id != run_id:
                raise ReplaySessionNotFoundError(run_id, session_id)
            count = len(await self._replay.actions(session_id))
        return found, count

    # --- Actions ----------------------------------------------------------------------

    async def apply_action(
        self, run_id: str, incident_id: str, request: ActionRequest
    ) -> tuple[ActionResult, bool]:
        """Record an action; returns `(result, created)`. One transaction."""
        fingerprint = request_fingerprint(run_id, incident_id, request)
        try:
            async with self._session.begin():
                session = await self._replay.get_session(request.session_id, lock=True)
                if session is None or session.run_id != run_id:
                    raise ReplaySessionNotFoundError(run_id, request.session_id)

                prior = await self._replay.action_by_key(
                    request.session_id, request.idempotency_key
                )
                events = await self._incident_events(run_id, incident_id)
                if prior is not None:
                    action, stored_fingerprint = prior
                    if stored_fingerprint != fingerprint:
                        raise IdempotencyConflictError(request.session_id, request.idempotency_key)
                    facts = await self._with_table_state(
                        incident_facts(run_id, incident_id, action.camera_id, events),
                        action.recording_ts_ms,
                    )
                    history = await self._replay.actions(
                        request.session_id, camera_id=action.camera_id, incident_id=incident_id
                    )
                    repeat = await self._repeat_of(
                        facts, request.session_id, action.recording_ts_ms
                    )
                    state = incident_state(
                        facts,
                        request.session_id,
                        history,
                        action.recording_ts_ms,
                        camera_verification=self._camera_verification,
                        repeat_of=repeat,
                    )
                    return ActionResult(action=action, replayed=True, state=state), False

                facts = incident_facts(run_id, incident_id, request.camera_id, events)
                existing = await self._replay.actions(
                    request.session_id, camera_id=request.camera_id, incident_id=incident_id
                )
                repeat = await self._repeat_of(facts, request.session_id, request.recording_ts_ms)
                check_action(
                    facts,
                    existing,
                    request,
                    camera_verification=self._camera_verification,
                    repeat_of=repeat,
                )
                facts = await self._with_table_state(facts, request.recording_ts_ms)
                action = await self._replay.add_action(
                    run_id=run_id,
                    incident_id=incident_id,
                    table_id=facts.table_id,
                    request=request,
                    fingerprint=fingerprint,
                    verification_grace_ms=(
                        self._grace_ms if request.action_type == "staff_completed" else None
                    ),
                )
                state = incident_state(
                    facts,
                    request.session_id,
                    [*existing, action],
                    request.recording_ts_ms,
                    camera_verification=self._camera_verification,
                )
        except IntegrityError as exc:
            # Only reachable if the session lock were bypassed; report it as a conflict.
            raise InvalidIncidentActionError(
                incident_id, "concurrent_conflict", "a competing action was stored first"
            ) from exc
        _logger.info(
            "Replay session %s: %s on %s/%s at %d ms",
            request.session_id,
            request.action_type,
            request.camera_id,
            incident_id,
            request.recording_ts_ms,
        )
        return ActionResult(action=action, replayed=False, state=state), True

    async def incident_state(
        self, run_id: str, incident_id: str, *, session_id: str, camera_id: str, as_of_ms: int
    ) -> IncidentStaffState:
        async with self._session.begin():
            session = await self._replay.get_session(session_id)
            if session is None or session.run_id != run_id:
                raise ReplaySessionNotFoundError(run_id, session_id)
            events = await self._incident_events(run_id, incident_id)
            facts = await self._with_table_state(
                incident_facts(run_id, incident_id, camera_id, events), as_of_ms
            )
            actions = await self._replay.actions(
                session_id, camera_id=camera_id, incident_id=incident_id
            )
            repeat = await self._repeat_of(facts, session_id, as_of_ms)
        return incident_state(
            facts,
            session_id,
            actions,
            as_of_ms,
            camera_verification=self._camera_verification,
            repeat_of=repeat,
        )

    async def session_incidents(
        self,
        run_id: str,
        session_id: str,
        *,
        camera_id: str | None = None,
        as_of_ms: int | None = None,
        statuses: Collection[IncidentStatus] = (),
    ) -> SessionIncidents:
        """Staff board: the 5B.1 incident projection plus this session's actions."""
        async with self._session.begin():
            session = await self._replay.get_session(session_id)
            if session is None or session.run_id != run_id:
                raise ReplaySessionNotFoundError(run_id, session_id)
            actions = await self._replay.actions(session_id, camera_id=camera_id)
        data = await AnalyticsService(self._session).load(
            run_id, camera_id=camera_id, as_of_ms=as_of_ms
        )
        projection = data.project()
        incidents = incidents_response(projection, statuses)
        every = incidents_response(projection, ()).incidents
        table_states = {
            (t.camera_id, t.table_id): (t.current_state if t.observed else None)
            for t in projection.tables
        }
        return session_board(
            session_id,
            incidents,
            actions,
            table_states=table_states,
            table_histories=projection.table_histories,
            all_incidents=every,
            verification_grace_ms=self._grace_ms,
            camera_verification=self._camera_verification,
        )

    async def _repeat_of(
        self, facts: IncidentFacts, session_id: str, as_of_ms: int
    ) -> CoveringCompletion | None:
        """The earlier completion this incident's alert repeats, if any (same visit)."""
        opened = facts.first(CleaningOpenedEvent, as_of_ms)
        if opened is None:
            return None
        on_table: list[IncidentAction] = [
            a
            for a in await self._replay.actions(session_id, camera_id=facts.camera_id)
            if a.table_id == facts.table_id
            and a.incident_id != facts.incident_id
            and a.action_type == "staff_completed"
            and a.recording_ts_ms <= as_of_ms
        ]
        if not on_table:
            return None
        history = await table_state_history(
            self._session, facts.run_id, facts.camera_id, facts.table_id, opened.ts_ms
        )
        return covering_completion(opened.ts_ms, on_table, history)

    async def _with_table_state(self, facts: IncidentFacts, as_of_ms: int) -> IncidentFacts:
        """Attach the table's latest camera state at `as_of_ms` (for verification only)."""
        latest = await latest_table_state(
            self._session, facts.run_id, facts.camera_id, facts.table_id, as_of_ms
        )
        if latest is None:
            return facts
        return incident_facts(
            facts.run_id, facts.incident_id, facts.camera_id, facts.events, (latest,)
        )

    async def _incident_events(self, run_id: str, incident_id: str) -> list[Event]:
        if await self._runs.get(run_id) is None:
            raise RunNotFoundError(run_id)
        return await self._events.query(
            run_id, EventQuery(incident_id=incident_id, limit=_INCIDENT_EVENT_LIMIT)
        )
