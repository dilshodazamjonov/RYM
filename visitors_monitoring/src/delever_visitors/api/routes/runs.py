"""Analysis run endpoints. Registering a run never starts video processing."""

from typing import Annotated

from fastapi import APIRouter, Query, status

from delever_visitors.api.cursors import (
    MAX_CURSOR_LENGTH,
    decode_run_cursor,
    encode_run_cursor,
)
from delever_visitors.api.dependencies import RunServiceDep
from delever_visitors.api.routes import ERROR_RESPONSES, RunIdPath
from delever_visitors.api.schemas import (
    RunCreateRequest,
    RunListResponse,
    RunResponse,
    RunUpdateRequest,
)
from delever_visitors.domain.queries import DEFAULT_RUN_PAGE_SIZE, MAX_RUN_PAGE_SIZE, RunListQuery
from delever_visitors.domain.runs import RunMode, RunStatus

router = APIRouter(prefix="/api/v1/runs", tags=["runs"], responses=ERROR_RESPONSES)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RunResponse)
async def create_run(body: RunCreateRequest, service: RunServiceDep) -> RunResponse:
    """Register a run in status `created` (409 if the run_id exists)."""
    run = await service.create_run(body.to_domain())
    return RunResponse.from_domain(run)


@router.get("", response_model=RunListResponse)
async def list_runs(
    service: RunServiceDep,
    limit: Annotated[int, Query(ge=1, le=MAX_RUN_PAGE_SIZE)] = DEFAULT_RUN_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=MAX_CURSOR_LENGTH)] = None,
    run_status: Annotated[RunStatus | None, Query(alias="status")] = None,
    mode: RunMode | None = None,
) -> RunListResponse:
    """Runs newest first (`created_at`, then `run_id`), keyset-paginated."""
    query = RunListQuery(
        status=run_status,
        mode=mode,
        after=decode_run_cursor(cursor) if cursor is not None else None,
        limit=limit,
    )
    page = await service.list_runs(query)
    next_cursor = encode_run_cursor(page.next_position) if page.next_position is not None else None
    return RunListResponse(
        items=[RunResponse.from_domain(run) for run in page.runs], next_cursor=next_cursor
    )


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(run_id: RunIdPath, service: RunServiceDep) -> RunResponse:
    return RunResponse.from_domain(await service.get_run(run_id))


@router.patch("/{run_id}", response_model=RunResponse)
async def update_run(
    run_id: RunIdPath, body: RunUpdateRequest, service: RunServiceDep
) -> RunResponse:
    """Change `status`, `started_at_utc` or `duration_ms`.

    Allowed status changes: created -> running | completed | failed | cancelled,
    running -> completed | failed | cancelled. Terminal runs cannot change;
    repeating current values is a no-op.
    """
    run = await service.update_run(run_id, body.to_domain())
    return RunResponse.from_domain(run)
