"""Adapter tests for the table pipeline's JSONL handoff (Otabek's format).

Uses only files and the standard library: Otabek's `delever_vision` package and
its dependencies are never imported.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.events import (
    SCHEMA_VERSION,
    CleaningOpenedEvent,
    CleaningResolvedEvent,
    EventSource,
    ReviewNeededEvent,
    TableEvent,
    TableStateEvent,
)
from delever_visitors.domain.tables import TableState
from delever_visitors.integrations.table_pipeline_jsonl import (
    iter_table_events,
    parse_table_event_line,
    read_table_events_jsonl,
)

# tests/unit/<file> -> parents[3] is the repository root containing unoccupied_tables/
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OTABEK_SAMPLE = REPOSITORY_ROOT / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"

ADAPTER_METADATA = {"schema_version", "source"}

VALID_LINE = (
    '{"run_id":"demo1","event_id":"t_T04_2000_41eb2f74ca","ts_ms":2000,"camera_id":"hall",'
    '"type":"table_state","table_id":"T04","state":"occupied","prev_state":"unknown",'
    '"confidence":1.0,"reason":"initial_observation"}'
)


def producer_record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = json.loads(VALID_LINE)
    record.update(overrides)
    return record


def without_adapter_metadata(event: TableEvent) -> dict[str, Any]:
    dumped = event.model_dump(mode="json", exclude_none=True)
    return {key: value for key, value in dumped.items() if key not in ADAPTER_METADATA}


def raw_records(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


# --- Representative fixture ---------------------------------------------------


@pytest.fixture
def fixture_path(fixtures_dir: Path) -> Path:
    return fixtures_dir / "table_events_producer_format.jsonl"


def test_fixture_converts_every_record(fixture_path: Path) -> None:
    events = read_table_events_jsonl(fixture_path)

    assert [type(event) for event in events] == [
        TableStateEvent,
        TableStateEvent,
        CleaningOpenedEvent,
        CleaningResolvedEvent,
        TableStateEvent,
        ReviewNeededEvent,
    ]


def test_missing_internal_metadata_is_populated(fixture_path: Path) -> None:
    for event in read_table_events_jsonl(fixture_path):
        assert event.schema_version == SCHEMA_VERSION
        assert event.source is EventSource.TABLE_PIPELINE


def test_every_producer_value_is_preserved(fixture_path: Path) -> None:
    events = read_table_events_jsonl(fixture_path)

    assert [without_adapter_metadata(event) for event in events] == raw_records(fixture_path)


def test_original_identifiers_and_timestamps_are_preserved(fixture_path: Path) -> None:
    opened = read_table_events_jsonl(fixture_path)[2]

    assert isinstance(opened, CleaningOpenedEvent)
    assert opened.event_id == "c_T01_50000_cccccccccc"
    assert opened.run_id == "fx1"
    assert opened.camera_id == "hall"
    assert opened.table_id == "T01"
    assert opened.incident_id == "inc_T01_50000_dddddddd"
    assert opened.ts_ms == 50_000
    # The producer's timer is authoritative: no second delay is applied.
    assert opened.duration_ms == 30_000


def test_optional_fields_preserved_or_absent(fixture_path: Path) -> None:
    events = read_table_events_jsonl(fixture_path)
    dirty, cleared = events[1], events[4]

    assert isinstance(dirty, TableStateEvent)
    assert dirty.state is TableState.DIRTY
    assert dirty.prev_state is TableState.OCCUPIED
    assert dirty.confidence == pytest.approx(0.88)
    assert dirty.reason == "departure_with_items"
    assert dirty.snapshot_path == "snapshots/fx1_hall_T01_dirty.jpg"

    assert isinstance(cleared, TableStateEvent)
    assert cleared.confidence is None
    assert cleared.reason is None
    assert cleared.snapshot_path is None


def test_cleaning_lifecycle_shares_incident_and_table(fixture_path: Path) -> None:
    events = read_table_events_jsonl(fixture_path)
    opened = next(e for e in events if isinstance(e, CleaningOpenedEvent))
    resolved = next(e for e in events if isinstance(e, CleaningResolvedEvent))

    assert opened.incident_id == resolved.incident_id
    assert opened.table_id == resolved.table_id
    assert opened.event_id != resolved.event_id
    assert resolved.ts_ms > opened.ts_ms


def test_review_needed_keeps_its_incident(fixture_path: Path) -> None:
    review = read_table_events_jsonl(fixture_path)[5]

    assert isinstance(review, ReviewNeededEvent)
    assert review.incident_id == "inc_T02_70000_22222222"
    assert review.table_id == "T02"


# --- Line handling -------------------------------------------------------------


def test_blank_lines_are_skipped_and_line_numbers_kept() -> None:
    bad = json.dumps(producer_record(state="messy"))

    with pytest.raises(ExternalEventFormatError) as excinfo:
        list(iter_table_events(["", VALID_LINE, "   ", bad], source_name="memory"))

    assert excinfo.value.line_number == 4
    assert excinfo.value.source_name == "memory"
    assert str(excinfo.value).startswith("memory:4:")


def test_crlf_line_endings_are_accepted() -> None:
    events = list(iter_table_events([VALID_LINE + "\r\n"]))

    assert events[0].event_id == "t_T04_2000_41eb2f74ca"


def test_utf8_bom_file_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text("﻿" + VALID_LINE + "\n", encoding="utf-8")

    assert read_table_events_jsonl(path)[0].ts_ms == 2000


def test_malformed_fixture_reports_file_and_line(fixtures_dir: Path) -> None:
    path = fixtures_dir / "table_events_malformed.jsonl"

    with pytest.raises(ExternalEventFormatError) as excinfo:
        read_table_events_jsonl(path)

    assert excinfo.value.line_number == 3
    assert "incident_id" in excinfo.value.detail
    assert str(path) in str(excinfo.value)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("not json", "invalid JSON"),
        ("[1, 2, 3]", "expected a JSON object"),
        (VALID_LINE[:-1], "invalid JSON"),
        (VALID_LINE.replace('"confidence":1.0', '"confidence":NaN'), "invalid JSON"),
        (VALID_LINE.replace('"ts_ms":2000', '"ts_ms":2000,"ts_ms":3000'), "duplicate key"),
    ],
)
def test_malformed_json(line: str, expected: str) -> None:
    with pytest.raises(ExternalEventFormatError, match=expected):
        parse_table_event_line(line)


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({k: v for k, v in producer_record().items() if k != "table_id"}, "table_id"),
        ({k: v for k, v in producer_record().items() if k != "event_id"}, "event_id"),
        ({k: v for k, v in producer_record().items() if k != "ts_ms"}, "ts_ms"),
        (producer_record(type="entered"), "unsupported event type"),
        (producer_record(type="potential_location_issue"), "unsupported event type"),
        (producer_record(type=["table_state"]), "unsupported event type"),
        (producer_record(source="table_pipeline"), "adapter-owned"),
        (producer_record(schema_version="1.0"), "adapter-owned"),
        (producer_record(occlusion_ratio=0.2), "occlusion_ratio"),
        (producer_record(ts_ms=-1), "ts_ms"),
        (producer_record(ts_ms=2000.5), "ts_ms"),
        (producer_record(ts_ms="2000"), "ts_ms"),
        (producer_record(confidence=1.5), "confidence"),
        (producer_record(state="messy"), "state"),
        (producer_record(state="unoccupied_dirty"), "state"),
        (producer_record(prev_state="occupied"), "prev_state"),
        (producer_record(table_id=""), "table_id"),
        (producer_record(type="cleaning_opened", incident_id="inc_1"), "duration_ms"),
        (producer_record(type="cleaning_resolved", duration_ms=10), "incident_id"),
    ],
)
def test_invalid_producer_records(record: dict[str, Any], expected: str) -> None:
    with pytest.raises(ExternalEventFormatError, match=expected):
        parse_table_event_line(json.dumps(record))


def test_errors_do_not_echo_record_values() -> None:
    record = producer_record(run_id="private value with spaces")

    with pytest.raises(ExternalEventFormatError) as excinfo:
        parse_table_event_line(json.dumps(record))

    assert "private value with spaces" not in str(excinfo.value)


def test_error_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="invalid JSON"):
        parse_table_event_line("{")


# --- Compatibility with Otabek's actual handoff sample ---------------------------


@pytest.mark.skipif(not OTABEK_SAMPLE.is_file(), reason="Otabek's handoff sample is not present")
def test_otabek_sample_is_fully_compatible() -> None:
    events = read_table_events_jsonl(OTABEK_SAMPLE)
    raw = raw_records(OTABEK_SAMPLE)

    assert len(events) == len(raw) > 0
    assert [without_adapter_metadata(event) for event in events] == raw
    assert all(event.source is EventSource.TABLE_PIPELINE for event in events)


@pytest.mark.skipif(not OTABEK_SAMPLE.is_file(), reason="Otabek's handoff sample is not present")
def test_otabek_sample_cleaning_lifecycle() -> None:
    events = read_table_events_jsonl(OTABEK_SAMPLE)
    opened = [e for e in events if isinstance(e, CleaningOpenedEvent)]
    resolved = [e for e in events if isinstance(e, CleaningResolvedEvent)]

    assert opened
    assert resolved
    opened_by_incident = {e.incident_id: e for e in opened}
    for closing in resolved:
        assert closing.incident_id in opened_by_incident
        assert closing.table_id == opened_by_incident[closing.incident_id].table_id
        assert closing.ts_ms >= opened_by_incident[closing.incident_id].ts_ms
