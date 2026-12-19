"""Event ingestion and chronological retrieval for one run.

The table pipeline's JSONL importer is deliberately not exposed here: public
endpoints never read server file paths.
"""

from typing import Annotated

from fastapi import APIRouter, Query

from delever_visitors.api.cursors import (
    MAX_CURSOR_LENGTH,
    decode_event_cursor,
    encode_event_cursor,
)
from delever_visitors.api.dependencies import EventQueryServiceDep, IngestionServiceDep
from delever_visitors.api.routes import ERROR_RESPONSES, RunIdPath
from delever_visitors.api.schemas import EventBatchRequest, EventListResponse, IngestionResponse
from delever_visitors.domain.queries import (
    DEFAULT_EVENT_PAGE_SIZE,
    MAX_EVENT_PAGE_SIZE,
    EventQuery,
)

router = APIRouter(
    prefix="/api/v1/runs/{run_id}/events", tags=["events"], responses=ERROR_RESPONSES
)

IdentifierQuery = Annotated[str | None, Query(min_length=1, max_length=256, pattern=r"^\S+$")]
EventTypeQuery = Annotated[
    list[str] | None, Query(alias="type", description="Repeat to match any of several types.")
]
FromTsQuery = Annotated[int | None, Query(ge=0, description="Inclusive lower bound on ts_ms.")]
ToTsQuery = Annotated[
    int | None, Query(ge=0, description="Inclusive upper bound on ts_ms; use the playhead.")
]


@router.post("", response_model=IngestionResponse)
async def ingest_events(
    run_id: RunIdPath, body: EventBatchRequest, service: IngestionServiceDep
) -> IngestionResponse:
    """Store a batch atomically and idempotently.

    * Every event must carry this run's `run_id` (422 otherwise).
    * Events already stored with identical content count as `duplicates`.
    * A reused `event_id` with different content rejects the whole batch (409).
    * Producer values (IDs, `ts_ms`, `duration_ms`, confidence, snapshots) are
      stored unchanged; no notification is sent.
    """
    result = await service.ingest(run_id, body.events)
    return IngestionResponse.from_domain(result)


@router.get("", response_model=EventListResponse, response_model_exclude_none=True)
async def list_events(
    run_id: RunIdPath,
    service: EventQueryServiceDep,
    camera_id: IdentifierQuery = None,
    event_type: EventTypeQuery = None,
    track_id: IdentifierQuery = None,
    table_id: IdentifierQuery = None,
    incident_id: IdentifierQuery = None,
    from_ts_ms: FromTsQuery = None,
    to_ts_ms: ToTsQuery = None,
    limit: Annotated[int, Query(ge=1, le=MAX_EVENT_PAGE_SIZE)] = DEFAULT_EVENT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=MAX_CURSOR_LENGTH)] = None,
) -> EventListResponse:
    """Events in (`ts_ms`, `event_id`) order, keyset-paginated.

    Timestamps are run-timeline milliseconds and are never scaled by playback
    speed. Unset optional event fields are omitted, as is `next_cursor` on the
    last page.
    """
    query = EventQuery(
        camera_id=camera_id,
        event_types=frozenset(event_type or ()),
        track_id=track_id,
        table_id=table_id,
        incident_id=incident_id,
        from_ts_ms=from_ts_ms,
        to_ts_ms=to_ts_ms,
        after=decode_event_cursor(cursor) if cursor is not None else None,
        limit=limit,
    )
    page = await service.list_events(run_id, query)
    next_position = page.next_position
    return EventListResponse(
        items=list(page.events),
        next_cursor=encode_event_cursor(next_position) if next_position is not None else None,
    )
