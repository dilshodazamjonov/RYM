"""API test fixtures: real app, routes, schemas and domain rules; in-memory persistence.

The services are replaced through `app.dependency_overrides`, so these tests
need no PostgreSQL server. The fakes reuse the same pure domain functions as
the real services (`prepare_event_batch`, `plan_run_update`, ...); SQL
behaviour itself is covered by the PostgreSQL integration tests.
"""

import copy
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from delever_visitors.api.app import create_app
from delever_visitors.api.dependencies import (
    get_event_query_service,
    get_ingestion_service,
    get_run_service,
)
from delever_visitors.core.errors import (
    EventConflictError,
    RunAlreadyExistsError,
    RunNotFoundError,
)
from delever_visitors.core.settings import Settings
from delever_visitors.domain.event_batches import (
    IngestionResult,
    find_conflicting_event_ids,
    prepare_event_batch,
)
from delever_visitors.domain.events import Event
from delever_visitors.domain.queries import (
    EventPage,
    EventQuery,
    RunListQuery,
    RunPage,
    event_sort_key,
    make_event_page,
    make_run_page,
)
from delever_visitors.domain.runs import (
    AnalysisRun,
    NewRun,
    RunStatus,
    RunUpdate,
    ensure_run_accepts_events,
    plan_run_update,
)

# Normalised events in the internal contract format (all optional fields that
# are unset are omitted, exactly as the API returns them).
EVENTS: list[dict[str, Any]] = [
    {
        "schema_version": "1.0",
        "event_id": "t_T01_2000_aaaaaaaaaa",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 2000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T01",
        "reason": "initial_observation",
        "type": "table_state",
        "state": "clear",
        "prev_state": "unknown",
    },
    {
        "schema_version": "1.0",
        "event_id": "t_T04_2000_bbbbbbbbbb",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 2000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T04",
        "type": "table_state",
        "state": "occupied",
        "prev_state": "unknown",
    },
    {
        "schema_version": "1.0",
        "event_id": "t_T04_31000_cccccccccc",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 31_000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T04",
        "reason": "departure_with_items",
        "snapshot_path": "snapshots/demo1_hall_T04_dirty.jpg",
        "type": "table_state",
        "state": "dirty",
        "prev_state": "occupied",
    },
    {
        "schema_version": "1.0",
        "event_id": "c_T04_76000_dddddddddd",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 76_000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T04",
        "reason": "dirty_threshold_exceeded",
        "snapshot_path": "snapshots/demo1_hall_T04_dirty.jpg",
        "incident_id": "inc_T04_76000_eeeeeeee",
        "duration_ms": 60_000,
        "type": "cleaning_opened",
    },
    {
        "schema_version": "1.0",
        "event_id": "v_P03_76000_ffffffffff",
        "run_id": "demo1",
        "camera_id": "door",
        "ts_ms": 76_000,
        "source": "visitor_pipeline",
        "confidence": 0.91,
        "track_id": "P03",
        "zone_id": "entrance_line",
        "type": "entered",
    },
    {
        "schema_version": "1.0",
        "event_id": "c_T04_119000_gggggggggg",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 119_000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T04",
        "incident_id": "inc_T04_76000_eeeeeeee",
        "duration_ms": 98_000,
        "reason": "sustained_clear_verified",
        "type": "cleaning_resolved",
    },
    {
        "schema_version": "1.0",
        "event_id": "t_T04_119000_hhhhhhhhhh",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 119_000,
        "source": "table_pipeline",
        "confidence": 1.0,
        "table_id": "T04",
        "reason": "table_cleared",
        "type": "table_state",
        "state": "clear",
        "prev_state": "dirty",
    },
]


class InMemoryBackend:
    """Stands in for PostgreSQL (single process, requests handled one at a time)."""

    def __init__(self) -> None:
        self.runs: dict[str, AnalysisRun] = {}
        self.events: dict[tuple[str, str], Event] = {}
        self._ticks = count()

    def now(self) -> datetime:
        return datetime(2026, 12, 19, 9, 0, tzinfo=UTC) + timedelta(seconds=next(self._ticks))

    def require_run(self, run_id: str) -> AnalysisRun:
        run = self.runs.get(run_id)
        if run is None:
            raise RunNotFoundError(run_id)
        return run


class FakeRunService:
    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    async def create_run(self, new_run: NewRun) -> AnalysisRun:
        if new_run.run_id in self._backend.runs:
            raise RunAlreadyExistsError(new_run.run_id)
        now = self._backend.now()
        data = {**new_run.model_dump(), "status": RunStatus.CREATED}
        run = AnalysisRun.model_validate({**data, "created_at": now, "updated_at": now})
        self._backend.runs[run.run_id] = run
        return run

    async def get_run(self, run_id: str) -> AnalysisRun:
        return self._backend.require_run(run_id)

    async def list_runs(self, query: RunListQuery) -> RunPage:
        ordered = sorted(
            self._backend.runs.values(), key=lambda run: (run.created_at, run.run_id), reverse=True
        )
        matching = [run for run in ordered if query.matches(run)]
        return make_run_page(matching[: query.limit + 1], query.limit)

    async def update_run(self, run_id: str, update: RunUpdate) -> AnalysisRun:
        run = self._backend.require_run(run_id)
        changes = plan_run_update(run, update)
        if changes.is_empty:
            return run
        values = {**changes.model_dump(exclude_none=True), "updated_at": self._backend.now()}
        updated = run.model_copy(update=values)
        self._backend.runs[run_id] = updated
        return updated


class FakeIngestionService:
    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    async def ingest(self, run_id: str, events: Sequence[Event]) -> IngestionResult:
        batch = prepare_event_batch(run_id, events)
        ensure_run_accepts_events(self._backend.require_run(run_id))
        stored = {
            event.event_id: self._backend.events[(run_id, event.event_id)]
            for event in batch.unique_events
            if (run_id, event.event_id) in self._backend.events
        }
        conflicts = find_conflicting_event_ids(batch.unique_events, stored)
        if conflicts:
            raise EventConflictError(run_id, conflicts, scope="stored")
        new = [event for event in batch.unique_events if event.event_id not in stored]
        for event in new:
            self._backend.events[(run_id, event.event_id)] = event
        return IngestionResult(run_id=run_id, received=batch.received, inserted=len(new))


class FakeEventQueryService:
    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    async def list_events(self, run_id: str, query: EventQuery) -> EventPage:
        self._backend.require_run(run_id)
        ordered = sorted(
            (event for (owner, _), event in self._backend.events.items() if owner == run_id),
            key=event_sort_key,
        )
        matching = [event for event in ordered if query.matches(event)]
        return make_event_page(matching[: query.limit + 1], query.limit)


@pytest.fixture
def events_payload() -> list[dict[str, Any]]:
    return copy.deepcopy(EVENTS)


@pytest.fixture
def backend() -> InMemoryBackend:
    return InMemoryBackend()


@pytest.fixture
def settings() -> Settings:
    # No database_url: anything not overridden must answer 503, never connect.
    return Settings(app_env="test", log_level="WARNING")


@pytest.fixture
def app(settings: Settings, backend: InMemoryBackend) -> FastAPI:
    application = create_app(settings)
    application.dependency_overrides[get_run_service] = lambda: FakeRunService(backend)
    application.dependency_overrides[get_ingestion_service] = lambda: FakeIngestionService(backend)
    application.dependency_overrides[get_event_query_service] = lambda: FakeEventQueryService(
        backend
    )
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def demo_run(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/v1/runs", json={"run_id": "demo1", "mode": "recorded"})
    assert response.status_code == 201
    body: dict[str, Any] = response.json()
    return body
