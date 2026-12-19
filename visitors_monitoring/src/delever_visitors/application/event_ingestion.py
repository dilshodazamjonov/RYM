"""Atomic, idempotent ingestion of normalised events into one run.

Algorithm (one transaction per call)
-----------------------------------
1. Validate the batch without the database (`prepare_event_batch`): every
   event must name the target run, and repeated event_ids inside the batch
   must be equivalent. Rows are sorted by event_id.
2. Lock the run row `FOR SHARE`: it must exist and accept events. The lock
   lets concurrent ingestions proceed but blocks a concurrent status change
   (e.g. to `completed`) until this batch commits or rolls back.
3. `INSERT ... ON CONFLICT (run_id, event_id) DO NOTHING RETURNING event_id`.
   The primary key decides what is new, including against concurrent
   transactions: a competing insert of the same key waits for the other
   transaction and then sees its committed row.
4. Read back every event that was not inserted and compare canonical content.
   Equivalent rows are idempotent duplicates; any difference raises
   `EventConflictError` and the whole batch rolls back, so stored events are
   never overwritten.

Events are stored exactly as validated: identifiers, `ts_ms`, `duration_ms`,
confidence and snapshot references are not recomputed. In particular a
`cleaning_opened` keeps the producer's `duration_ms` (the table pipeline owns
its timer); no second cleaning threshold is applied and no cleaning event is
derived here. Ingestion has no side effects besides the database write: it
never sends notifications, so replaying or re-importing a run is safe.
"""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.core.errors import EventConflictError, RunNotFoundError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.event_batches import (
    IngestionResult,
    PreparedBatch,
    find_conflicting_event_ids,
    prepare_event_batch,
)
from delever_visitors.domain.events import Event
from delever_visitors.domain.runs import ensure_run_accepts_events
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository

_logger = get_logger(__name__)


class StoredEventMissingError(RuntimeError):
    """A conflicting key was reported but its row is not visible (should not happen)."""


class EventIngestionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._runs = RunRepository(session)
        self._events = EventRepository(session)

    async def ingest(self, run_id: str, events: Sequence[Event]) -> IngestionResult:
        """Store a batch atomically; return received / inserted / duplicate counts."""
        batch = prepare_event_batch(run_id, events)

        async with self._session.begin():
            run = await self._runs.get(run_id, lock="share")
            if run is None:
                raise RunNotFoundError(run_id)
            ensure_run_accepts_events(run)
            result = await self.ingest_prepared(batch)

        _logger.info(
            "Ingested run %s: received=%d inserted=%d duplicates=%d",
            run_id,
            result.received,
            result.inserted,
            result.duplicates,
        )
        return result

    async def ingest_prepared(self, batch: PreparedBatch) -> IngestionResult:
        """Steps 3-4 inside the caller's transaction.

        The caller must already hold a lock on the run row (`share` or `update`)
        and have checked that the run accepts events.
        """
        run_id = batch.run_id
        inserted = await self._events.insert_new(batch.unique_events)
        skipped = [event for event in batch.unique_events if event.event_id not in inserted]
        if skipped:
            stored = await self._events.get_by_ids(run_id, [e.event_id for e in skipped])
            missing = sorted({event.event_id for event in skipped} - stored.keys())
            if missing:
                raise StoredEventMissingError(
                    f"{len(missing)} existing event(s) of run {run_id!r} are not visible"
                )
            conflicts = find_conflicting_event_ids(skipped, stored)
            if conflicts:
                raise EventConflictError(run_id, conflicts, scope="stored")
        return IngestionResult(run_id=run_id, received=batch.received, inserted=len(inserted))
