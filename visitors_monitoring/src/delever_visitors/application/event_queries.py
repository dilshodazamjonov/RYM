"""Read access to stored events: filtered, chronological, keyset-paginated.

Ordering, tie-breaking and filter semantics are defined in `domain.queries`.
No analytics or state reconstruction happens here (later stages).
"""

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.core.errors import RunNotFoundError
from delever_visitors.domain.queries import EventPage, EventQuery, make_event_page
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository


class EventQueryService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._runs = RunRepository(session)
        self._events = EventRepository(session)

    async def list_events(self, run_id: str, query: EventQuery) -> EventPage:
        """One page of the run's events; raise `RunNotFoundError` for an unknown run."""
        async with self._session.begin():
            if await self._runs.get(run_id) is None:
                raise RunNotFoundError(run_id)
            fetched = await self._events.query(run_id, query)
        return make_event_page(fetched, query.limit)
