"""Lossless mapping between domain events and operational_events rows (no database).

JSONB storage is simulated with a json.dumps / json.loads round trip of the
`attributes` column, which is what psycopg does for JSONB values.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.domain.events import (
    CleaningOpenedEvent,
    Event,
    dump_event_json,
    parse_event,
)
from delever_visitors.infrastructure.database.event_mapping import (
    ATTRIBUTES_COLUMN,
    EVENT_ROW_COLUMNS,
    PROMOTED_EVENT_FIELDS,
    StoredEventFormatError,
    event_from_row,
    event_to_row,
)
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl

# tests/unit/<file> -> parents[3] is the repository root containing unoccupied_tables/
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OTABEK_SAMPLE = REPOSITORY_ROOT / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"

COMMON: dict[str, Any] = {"run_id": "r1", "camera_id": "hall"}

ONE_OF_EACH_TYPE: list[dict[str, Any]] = [
    {
        **COMMON,
        "camera_id": "door",
        "event_id": "v_P01_1000_aaaaaaaaaa",
        "ts_ms": 1000,
        "type": "entered",
        "track_id": "P01",
        "zone_id": "entrance_line",
        "confidence": 0.91,
    },
    {**COMMON, "event_id": "v_P01_9000_b", "ts_ms": 9000, "type": "exited", "track_id": "P01"},
    {
        **COMMON,
        "event_id": "v_P02_5000_c",
        "ts_ms": 5000,
        "type": "cashier_visited",
        "track_id": "P02",
        "zone_id": "cashier",
    },
    {**COMMON, "event_id": "v_P04_7000_d", "ts_ms": 7000, "type": "track_lost", "track_id": "P04"},
    {
        **COMMON,
        "event_id": "t_T04_31000_325441e4ad",
        "ts_ms": 31_000,
        "type": "table_state",
        "table_id": "T04",
        "state": "dirty",
        "prev_state": "occupied",
        "confidence": 1.0,
        "reason": "departure_with_items",
        "snapshot_path": "snapshots/demo1_hall_T04_dirty.jpg",
    },
    {
        **COMMON,
        "event_id": "c_T04_76000_d9e4a33635",
        "ts_ms": 76_000,
        "type": "cleaning_opened",
        "table_id": "T04",
        "incident_id": "inc_T04_76000_d086020f",
        "duration_ms": 60_000,
        "confidence": 1.0,
        "reason": "dirty_threshold_exceeded",
    },
    {
        **COMMON,
        "event_id": "c_T04_119000_9e37072bf1",
        "ts_ms": 119_000,
        "type": "cleaning_resolved",
        "table_id": "T04",
        "incident_id": "inc_T04_76000_d086020f",
        "duration_ms": 98_000,
    },
    {
        **COMMON,
        "event_id": "c_T02_80000_e",
        "ts_ms": 80_000,
        "type": "review_needed",
        "table_id": "T02",
        "incident_id": "inc_T02_70000_22222222",
    },
    {
        **COMMON,
        "event_id": "a_T07_0_f",
        "ts_ms": 0,
        "type": "potential_location_issue",
        "table_id": "T07",
        "opportunity_count": 5,
        "selection_count": 0,
    },
]


def jsonb_round_trip(row: dict[str, Any]) -> dict[str, Any]:
    stored = dict(row)
    stored[ATTRIBUTES_COLUMN] = json.loads(json.dumps(row[ATTRIBUTES_COLUMN]))
    return stored


@pytest.fixture(params=ONE_OF_EACH_TYPE, ids=lambda data: str(data["type"]))
def event(request: pytest.FixtureRequest) -> Event:
    return parse_event(request.param)


def test_row_has_exactly_the_table_columns(event: Event) -> None:
    row = event_to_row(event)

    assert tuple(row) == EVENT_ROW_COLUMNS


def test_attributes_never_repeat_promoted_columns(event: Event) -> None:
    attributes = event_to_row(event)[ATTRIBUTES_COLUMN]

    assert not set(attributes) & set(PROMOTED_EVENT_FIELDS)


def test_round_trip_is_lossless(event: Event) -> None:
    rebuilt = event_from_row(jsonb_round_trip(event_to_row(event)))

    assert rebuilt == event
    assert type(rebuilt) is type(event)
    assert dump_event_json(rebuilt) == dump_event_json(event)


def test_unset_optionals_are_not_stored(event: Event) -> None:
    row = event_to_row(event)
    unset = {key for key, value in event.model_dump().items() if value is None}

    assert not unset & set(row[ATTRIBUTES_COLUMN])
    for name in unset & set(PROMOTED_EVENT_FIELDS):
        assert row[name] is None


def test_cleaning_opened_layout_preserves_producer_values() -> None:
    event = parse_event(ONE_OF_EACH_TYPE[5])
    row = event_to_row(event)

    assert row["event_id"] == "c_T04_76000_d9e4a33635"
    assert row["incident_id"] == "inc_T04_76000_d086020f"
    assert row["table_id"] == "T04"
    assert row["ts_ms"] == 76_000
    assert row["source"] == "table_pipeline"
    assert row["schema_version"] == "1.0"
    assert row["track_id"] is None
    assert row[ATTRIBUTES_COLUMN] == {
        "duration_ms": 60_000,
        "reason": "dirty_threshold_exceeded",
    }


def test_integers_stay_strict_integers_after_jsonb() -> None:
    event = parse_event(ONE_OF_EACH_TYPE[5])

    rebuilt = event_from_row(jsonb_round_trip(event_to_row(event)))

    assert isinstance(rebuilt, CleaningOpenedEvent)
    assert type(rebuilt.duration_ms) is int
    assert rebuilt.duration_ms == 60_000


def test_attributes_repeating_a_column_are_rejected() -> None:
    row = event_to_row(parse_event(ONE_OF_EACH_TYPE[4]))
    row[ATTRIBUTES_COLUMN] = {**row[ATTRIBUTES_COLUMN], "ts_ms": 1}

    with pytest.raises(StoredEventFormatError, match="ts_ms"):
        event_from_row(row)


def test_non_object_attributes_are_rejected() -> None:
    row = event_to_row(parse_event(ONE_OF_EACH_TYPE[4]))
    row[ATTRIBUTES_COLUMN] = ["not", "an", "object"]

    with pytest.raises(StoredEventFormatError):
        event_from_row(row)


def test_rows_violating_the_contract_are_rejected() -> None:
    row = event_to_row(parse_event(ONE_OF_EACH_TYPE[5]))
    row[ATTRIBUTES_COLUMN] = {"unexpected": True, **row[ATTRIBUTES_COLUMN]}

    with pytest.raises(ValidationError):
        event_from_row(row)


@pytest.mark.skipif(not OTABEK_SAMPLE.is_file(), reason="Otabek's handoff sample is not present")
def test_otabek_sample_round_trips_losslessly() -> None:
    events = read_table_events_jsonl(OTABEK_SAMPLE)

    rebuilt = [event_from_row(jsonb_round_trip(event_to_row(event))) for event in events]

    assert rebuilt == events
    assert [dump_event_json(e) for e in rebuilt] == [dump_event_json(e) for e in events]
