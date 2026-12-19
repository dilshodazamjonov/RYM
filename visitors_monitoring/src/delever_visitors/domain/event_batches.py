"""Pure batch rules for event ingestion (no database access).

Equivalence
-----------
Two events with the same `(run_id, event_id)` are *equivalent* when their
canonical business content is identical: the contract JSON form
(`model_dump(mode="json", exclude_none=True)`). Database metadata such as
`ingested_at` is never part of it. An optional field that is absent and one
that is explicitly `null` are therefore equivalent.

* Equivalent duplicates are idempotent: they are counted, never re-inserted.
* Different content under one `event_id` is a conflict: the whole batch is
  rejected and nothing is written.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from delever_visitors.core.errors import EventConflictError, EventRunMismatchError
from delever_visitors.domain.events import Event


def canonical_event_content(event: Event) -> dict[str, Any]:
    """Comparable business content of an event (contract JSON, unset optionals omitted)."""
    return event.model_dump(mode="json", exclude_none=True)


def events_equivalent(first: Event, second: Event) -> bool:
    return canonical_event_content(first) == canonical_event_content(second)


@dataclass(frozen=True, slots=True)
class PreparedBatch:
    """A validated batch: one event per event_id, sorted by event_id.

    Sorting gives every concurrent ingestion the same row-locking order, which
    prevents deadlocks between overlapping batches.
    """

    run_id: str
    received: int
    unique_events: tuple[Event, ...]


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Outcome of one atomic ingestion call.

    `duplicates` counts every received event that was not inserted: repeats
    inside the batch and events already stored with equivalent content.
    """

    run_id: str
    received: int
    inserted: int

    @property
    def duplicates(self) -> int:
        return self.received - self.inserted


def prepare_event_batch(run_id: str, events: Sequence[Event]) -> PreparedBatch:
    """Check run ownership and in-batch duplicates before touching the database.

    Raises `EventRunMismatchError` when an event names another run, and
    `EventConflictError(scope="batch")` when one event_id appears with
    different content.
    """
    mismatched = tuple(event.event_id for event in events if event.run_id != run_id)
    if mismatched:
        raise EventRunMismatchError(run_id, mismatched)

    by_id: dict[str, Event] = {}
    conflicting: set[str] = set()
    for event in events:
        first = by_id.setdefault(event.event_id, event)
        if first is not event and not events_equivalent(first, event):
            conflicting.add(event.event_id)
    if conflicting:
        raise EventConflictError(run_id, tuple(sorted(conflicting)), scope="batch")

    unique = tuple(sorted(by_id.values(), key=lambda event: event.event_id))
    return PreparedBatch(run_id=run_id, received=len(events), unique_events=unique)


def find_conflicting_event_ids(
    incoming: Sequence[Event], stored: Mapping[str, Event]
) -> tuple[str, ...]:
    """Sorted event_ids whose stored version differs from the incoming one.

    Events missing from `stored` are not reported here; callers decide how to
    treat them.
    """
    conflicts = {
        event.event_id
        for event in incoming
        if event.event_id in stored and not events_equivalent(stored[event.event_id], event)
    }
    return tuple(sorted(conflicts))
