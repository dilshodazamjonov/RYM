"""Event and run persistence against a real PostgreSQL test database."""

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.event_queries import EventQueryService
from delever_visitors.application.runs import RunService
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import (
    EventConflictError,
    InvalidRunTransitionError,
    RunAlreadyExistsError,
    RunNotFoundError,
    RunNotWritableError,
)
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.events import Event, dump_event_json, parse_event
from delever_visitors.domain.queries import EventPosition, EventQuery, RunListQuery, event_sort_key
from delever_visitors.domain.runs import AnalysisRun, NewRun, RunMode, RunStatus, RunUpdate
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import OPERATIONAL_EVENTS

pytestmark = pytest.mark.integration

RUN_ID = "itest_run"


def event(event_id: str, ts_ms: int, **fields: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": event_id,
        "run_id": RUN_ID,
        "camera_id": "hall",
        "ts_ms": ts_ms,
        "type": "table_state",
        "table_id": "T04",
        "state": "dirty",
        "confidence": 0.875,
        **fields,
    }
    return parse_event(data)


BATCH: tuple[Event, ...] = (
    event("t_b", 2000, state="clear"),
    event("t_a", 2000, state="occupied", snapshot_path="snapshots/a.jpg"),
    event("t_c", 31_000, prev_state="occupied", reason="departure_with_items"),
    parse_event(
        {
            "event_id": "c_T04_76000_x",
            "run_id": RUN_ID,
            "camera_id": "hall",
            "ts_ms": 76_000,
            "type": "cleaning_opened",
            "table_id": "T04",
            "incident_id": "inc_1",
            "duration_ms": 60_000,
        }
    ),
    parse_event(
        {
            "event_id": "v_P03_76000_y",
            "run_id": RUN_ID,
            "camera_id": "door",
            "ts_ms": 76_000,
            "type": "entered",
            "track_id": "P03",
            "zone_id": "entrance_line",
            "confidence": 0.91,
        }
    ),
)


async def create_run(database: Database, run_id: str = RUN_ID) -> AnalysisRun:
    async with database.session() as session:
        return await RunService(session).create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED))


async def ingest(database: Database, events: Sequence[Event]) -> IngestionResult:
    async with database.session() as session:
        return await EventIngestionService(session).ingest(RUN_ID, events)


async def list_all(database: Database, query: EventQuery | None = None) -> list[Event]:
    async with database.session() as session:
        page = await EventQueryService(session).list_events(RUN_ID, query or EventQuery(limit=1000))
    return list(page.events)


async def count_rows(database: Database) -> int:
    async with database.engine.connect() as connection:
        result = await connection.execute(select(func.count()).select_from(OPERATIONAL_EVENTS))
        return int(result.scalar_one())


# --- Persistence and reconstruction ---------------------------------------------------------


def test_events_round_trip_losslessly(database_url: str) -> None:
    async def scenario() -> None:
        async with Database.create(database_url) as database:
            await create_run(database)
            result = await ingest(database, BATCH)
            stored = await list_all(database)

        assert (result.received, result.inserted, result.duplicates) == (5, 5, 0)
        assert stored == sorted(BATCH, key=event_sort_key)
        assert [dump_event_json(e) for e in stored] == [
            dump_event_json(e) for e in sorted(BATCH, key=event_sort_key)
        ]

    run_async(scenario())


def test_repeated_identical_ingestion_inserts_nothing(database_url: str) -> None:
    async def scenario() -> None:
        async with Database.create(database_url) as database:
            await create_run(database)
            await ingest(database, BATCH)
            again = await ingest(database, [*reversed(BATCH), BATCH[0]])
            rows = await count_rows(database)

        assert (again.received, again.inserted, again.duplicates) == (6, 0, 6)
        assert rows == len(BATCH)

    run_async(scenario())


def test_conflicting_duplicate_rolls_back_the_whole_batch(database_url: str) -> None:
    async def scenario() -> None:
        async with Database.create(database_url) as database:
            await create_run(database)
            await ingest(database, BATCH[:2])
            changed = event("t_a", 2000, state="occupied", confidence=0.5)
            new = event("t_new", 90_000)

            with pytest.raises(EventConflictError) as excinfo:
                await ingest(database, [new, changed])

            stored_ids = [e.event_id for e in await list_all(database)]
            original = next(e for e in await list_all(database) if e.event_id == "t_a")

        assert excinfo.value.event_ids == ("t_a",)
        assert excinfo.value.scope == "stored"
        assert "t_new" not in stored_ids
        assert original == BATCH[1]

    run_async(scenario())


def test_missing_and_closed_runs_reject_events(database_url: str) -> None:
    async def scenario() -> None:
        async with Database.create(database_url) as database:
            with pytest.raises(RunNotFoundError):
                await ingest(database, BATCH)

            await create_run(database)
            async with database.session() as session:
                await RunService(session).update_run(RUN_ID, RunUpdate(status=RunStatus.CANCELLED))
            with pytest.raises(RunNotWritableError):
                await ingest(database, BATCH)
            assert await count_rows(database) == 0

    run_async(scenario())


def test_database_constraints_back_the_domain_rules(database_url: str) -> None:
    async def execute(database: Database, statement: str) -> None:
        async with database.engine.begin() as connection:
            await connection.exec_driver_sql(statement)

    async def scenario() -> None:
        async with Database.create(database_url) as database:
            await create_run(database)
            for statement in (
                "INSERT INTO operational_events (run_id, event_id, schema_version, camera_id,"
                " type, source, ts_ms) VALUES ('itest_run', 'neg', '1.0', 'hall',"
                " 'table_state', 'table_pipeline', -1)",
                "INSERT INTO operational_events (run_id, event_id, schema_version, camera_id,"
                " type, source, ts_ms, confidence) VALUES ('itest_run', 'conf', '1.0', 'hall',"
                " 'table_state', 'table_pipeline', 1, 1.5)",
                "INSERT INTO operational_events (run_id, event_id, schema_version, camera_id,"
                " type, source, ts_ms) VALUES ('no_such_run', 'fk', '1.0', 'hall',"
                " 'table_state', 'table_pipeline', 1)",
            ):
                with pytest.raises(IntegrityError, match="violates"):
                    await execute(database, statement)

    run_async(scenario())


# --- Ordering and pagination ------------------------------------------------------------------


def test_pages_are_stable_for_equal_timestamps(database_url: str) -> None:
    same_instant = [event(f"t_{letter}", 5000) for letter in "edcba"]

    async def scenario() -> list[str]:
        collected: list[str] = []
        async with Database.create(database_url) as database:
            await create_run(database)
            await ingest(database, same_instant[:2])
            await ingest(database, same_instant[2:])
            after: EventPosition | None = None
            for _ in range(10):
                async with database.session() as session:
                    page = await EventQueryService(session).list_events(
                        RUN_ID, EventQuery(after=after, limit=2)
                    )
                collected.extend(e.event_id for e in page.events)
                if page.next_position is None:
                    break
                after = page.next_position
        return collected

    assert run_async(scenario()) == ["t_a", "t_b", "t_c", "t_d", "t_e"]


def test_filters_and_playback_position(database_url: str) -> None:
    async def scenario() -> dict[str, list[str]]:
        async with Database.create(database_url) as database:
            await create_run(database)
            await ingest(database, BATCH)
            queries = {
                "door": EventQuery(camera_id="door"),
                "cleaning": EventQuery(event_types=frozenset({"cleaning_opened"})),
                "track": EventQuery(track_id="P03"),
                "incident": EventQuery(incident_id="inc_1"),
                "table": EventQuery(table_id="T04", event_types=frozenset({"table_state"})),
                "range": EventQuery(from_ts_ms=31_000, to_ts_ms=76_000),
                "playhead": EventQuery(to_ts_ms=31_000),
            }
            found: dict[str, list[str]] = {}
            for name, query in queries.items():
                found[name] = [e.event_id for e in await list_all(database, query)]
            return found

    results = run_async(scenario())

    assert results["door"] == ["v_P03_76000_y"]
    assert results["cleaning"] == ["c_T04_76000_x"]
    assert results["track"] == ["v_P03_76000_y"]
    assert results["incident"] == ["c_T04_76000_x"]
    assert results["table"] == ["t_a", "t_b", "t_c"]
    assert results["range"] == ["t_c", "c_T04_76000_x", "v_P03_76000_y"]
    assert results["playhead"] == ["t_a", "t_b", "t_c"]


# --- Concurrency ------------------------------------------------------------------------------


def test_concurrent_overlapping_ingestion_stores_each_event_once(database_url: str) -> None:
    async def scenario() -> tuple[list[IngestionResult], int]:
        async with Database.create(database_url, pool_size=4) as database:
            await create_run(database)
            batches = [list(BATCH), list(reversed(BATCH)), list(BATCH[1:4]), list(BATCH[:2])]
            results = await asyncio.gather(*(ingest(database, batch) for batch in batches))
            return list(results), await count_rows(database)

    results, rows = run_async(scenario())

    assert rows == len(BATCH)
    assert sum(result.inserted for result in results) == len(BATCH)
    assert all(result.inserted + result.duplicates == result.received for result in results)


def test_concurrent_conflicting_versions_store_exactly_one(database_url: str) -> None:
    version_a = event("t_race", 7000, confidence=0.1)
    version_b = event("t_race", 7000, confidence=0.9)

    async def scenario() -> tuple[list[IngestionResult | BaseException], list[Event]]:
        async with Database.create(database_url, pool_size=2) as database:
            await create_run(database)
            outcomes = await asyncio.gather(
                ingest(database, [version_a]),
                ingest(database, [version_b]),
                return_exceptions=True,
            )
            return list(outcomes), await list_all(database)

    outcomes, stored = run_async(scenario())

    assert sum(isinstance(outcome, IngestionResult) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, EventConflictError) for outcome in outcomes) == 1
    assert len(stored) == 1
    assert stored[0] in (version_a, version_b)


# --- Runs -------------------------------------------------------------------------------------


def test_run_lifecycle_is_persisted(database_url: str) -> None:
    async def scenario() -> None:
        async with Database.create(database_url) as database:
            created = await create_run(database)
            with pytest.raises(RunAlreadyExistsError):
                await create_run(database)

            async with database.session() as session:
                service = RunService(session)
                running = await service.update_run(RUN_ID, RunUpdate(status=RunStatus.RUNNING))
                done = await service.update_run(
                    RUN_ID, RunUpdate(status=RunStatus.COMPLETED, duration_ms=120_000)
                )
                with pytest.raises(InvalidRunTransitionError):
                    await service.update_run(RUN_ID, RunUpdate(status=RunStatus.RUNNING))
                reloaded = await service.get_run(RUN_ID)

        assert created.status is RunStatus.CREATED
        assert running.status is RunStatus.RUNNING
        assert done.duration_ms == 120_000
        assert reloaded == done
        assert done.updated_at >= created.created_at
        assert done.metadata == {}

    run_async(scenario())


def test_run_listing_is_newest_first(database_url: str) -> None:
    async def scenario() -> list[str]:
        async with Database.create(database_url) as database:
            for run_id in ("r1", "r2", "r3"):
                await create_run(database, run_id)
            collected: list[str] = []
            query = RunListQuery(limit=2)
            for _ in range(5):
                async with database.session() as session:
                    page = await RunService(session).list_runs(query)
                collected.extend(run.run_id for run in page.runs)
                if page.next_position is None:
                    break
                query = RunListQuery(after=page.next_position, limit=2)
            return collected

    assert run_async(scenario()) == ["r3", "r2", "r1"]
