"""Analysis run registration and lifecycle.

Registering a run does not start any video processing; it only creates the
record that events are attached to.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.core.errors import RunAlreadyExistsError, RunNotFoundError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.queries import RunListQuery, RunPage, make_run_page
from delever_visitors.domain.runs import AnalysisRun, NewRun, RunUpdate, plan_run_update
from delever_visitors.infrastructure.database.repositories import RunRepository

_logger = get_logger(__name__)


class RunService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._runs = RunRepository(session)

    async def create_run(self, new_run: NewRun) -> AnalysisRun:
        """Register a run in status `created`; raise `RunAlreadyExistsError` on reuse."""
        async with self._session.begin():
            created = await self._runs.add(new_run)
        if created is None:
            raise RunAlreadyExistsError(new_run.run_id)
        _logger.info("Registered %s run %s", created.mode.value, created.run_id)
        return created

    async def get_run(self, run_id: str) -> AnalysisRun:
        async with self._session.begin():
            run = await self._runs.get(run_id)
        if run is None:
            raise RunNotFoundError(run_id)
        return run

    async def list_runs(self, query: RunListQuery) -> RunPage:
        async with self._session.begin():
            fetched = await self._runs.list_page(query)
        return make_run_page(fetched, query.limit)

    async def update_run(self, run_id: str, update: RunUpdate) -> AnalysisRun:
        """Apply a validated lifecycle update under a row lock.

        The run row is locked (`SELECT ... FOR UPDATE`) so concurrent updates
        and ingestion see each other's committed status. An update that
        changes nothing returns the run unchanged.
        """
        async with self._session.begin():
            run = await self._runs.get(run_id, lock="update")
            if run is None:
                raise RunNotFoundError(run_id)
            changes = plan_run_update(run, update)
            if changes.is_empty:
                return run
            updated = await self._runs.update(run_id, changes)
        if changes.status is not None:
            _logger.info("Run %s status %s -> %s", run_id, run.status.value, updated.status.value)
        return updated
