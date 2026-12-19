"""Otabek's actual handoff sample, imported into PostgreSQL through the internal importer.

Expectations for the current sample (unoccupied_tables/handoff/sample_table_events.jsonl,
checked when these tests were written): 11 records in run "demo1"; a
`cleaning_opened` at 76 000 ms with `duration_ms` 60 000 for a table first
classified dirty at 31 000 ms, and a `cleaning_resolved` at 119 000 ms with
`duration_ms` 98 000. The producer credits guest-departure time before the dirty
classification, so 60 000 is deliberately not 76 000 - 31 000.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.application.event_queries import EventQueryService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import import_table_events_jsonl
from delever_visitors.core.async_runner import run_async
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.events import (
    CleaningOpenedEvent,
    CleaningResolvedEvent,
    Event,
    TableStateEvent,
)
from delever_visitors.domain.queries import EventQuery
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.domain.tables import TableState
from delever_visitors.infrastructure.database.engine import Database

pytestmark = pytest.mark.integration

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SAMPLE = REPOSITORY_ROOT / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"
RUN_ID = "demo1"

requires_sample = pytest.mark.skipif(
    not SAMPLE.is_file(), reason="Otabek's handoff sample is not present"
)


def raw_records() -> list[dict[str, Any]]:
    lines = SAMPLE.read_text(encoding="utf-8-sig").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def import_twice(url: str) -> tuple[IngestionResult, IngestionResult, list[Event]]:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id=RUN_ID, mode=RunMode.RECORDED))
        first = await import_table_events_jsonl(session, RUN_ID, SAMPLE)
        second = await import_table_events_jsonl(session, RUN_ID, SAMPLE)
        page = await EventQueryService(session).list_events(RUN_ID, EventQuery(limit=1000))
    return first, second, list(page.events)


@requires_sample
def test_sample_contents_match_the_documented_expectations() -> None:
    records = raw_records()

    assert len(records) == 11
    assert {record["run_id"] for record in records} == {RUN_ID}


@requires_sample
def test_sample_import_is_complete_idempotent_and_lossless(database_url: str) -> None:
    first, second, stored = run_async(import_twice(database_url))
    records = raw_records()

    # All 11 records are accepted; the first import inserts them all.
    assert (first.received, first.inserted, first.duplicates) == (11, 11, 0)
    # A second identical import inserts nothing.
    assert (second.received, second.inserted, second.duplicates) == (11, 0, 11)
    assert len(stored) == 11

    # Identifiers and timestamps are unchanged (compared as sets: the stored
    # order is (ts_ms, event_id), the file order is the producer's).
    stored_keys = {(e.event_id, e.ts_ms, e.camera_id, e.run_id) for e in stored}
    file_keys = {(r["event_id"], r["ts_ms"], r["camera_id"], r["run_id"]) for r in records}
    assert stored_keys == file_keys

    # Every producer value survives: the stored events equal the file records
    # plus only the adapter's schema_version and source.
    stored_by_id = {
        e.event_id: {
            k: v
            for k, v in e.model_dump(mode="json", exclude_none=True).items()
            if k not in {"schema_version", "source"}
        }
        for e in stored
    }
    assert stored_by_id == {record["event_id"]: record for record in records}


@requires_sample
def test_producer_cleaning_durations_are_preserved(database_url: str) -> None:
    _, _, stored = run_async(import_twice(database_url))

    dirty = next(
        e for e in stored if isinstance(e, TableStateEvent) and e.state is TableState.DIRTY
    )
    opened = next(e for e in stored if isinstance(e, CleaningOpenedEvent))
    resolved = next(e for e in stored if isinstance(e, CleaningResolvedEvent))

    assert (dirty.table_id, dirty.ts_ms) == ("T04", 31_000)
    assert (opened.ts_ms, opened.duration_ms) == (76_000, 60_000)
    assert opened.duration_ms != opened.ts_ms - dirty.ts_ms  # not recomputed
    assert (resolved.ts_ms, resolved.duration_ms) == (119_000, 98_000)
    assert opened.incident_id == resolved.incident_id == "inc_T04_76000_d086020f"
    assert sum(isinstance(e, CleaningOpenedEvent) for e in stored) == 1  # no derived duplicates
