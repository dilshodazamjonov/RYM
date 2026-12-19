"""Batch validation, duplicate equivalence and conflict detection (no database)."""

from typing import Any

import pytest

from delever_visitors.core.errors import EventConflictError, EventRunMismatchError
from delever_visitors.domain.event_batches import (
    IngestionResult,
    canonical_event_content,
    events_equivalent,
    find_conflicting_event_ids,
    prepare_event_batch,
)
from delever_visitors.domain.events import Event, parse_event


def table_state(event_id: str, ts_ms: int = 2000, **overrides: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": event_id,
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": ts_ms,
        "type": "table_state",
        "source": "table_pipeline",
        "table_id": "T01",
        "state": "clear",
        "prev_state": "unknown",
        "confidence": 1.0,
    }
    data.update(overrides)
    return parse_event(data)


def cleaning_opened(**overrides: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": "c_T04_76000_d9e4a33635",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 76_000,
        "type": "cleaning_opened",
        "source": "table_pipeline",
        "table_id": "T04",
        "incident_id": "inc_T04_76000_d086020f",
        "duration_ms": 60_000,
        "confidence": 1.0,
    }
    data.update(overrides)
    return parse_event(data)


# --- Canonical content ---------------------------------------------------------------


def test_canonical_content_is_contract_json_without_unset_optionals() -> None:
    content = canonical_event_content(table_state("t_1"))

    assert content["source"] == "table_pipeline"
    assert content["state"] == "clear"
    assert "reason" not in content
    assert "snapshot_path" not in content


def test_explicit_null_equals_absent_optional() -> None:
    absent = table_state("t_1")
    explicit_null = table_state("t_1", reason=None, snapshot_path=None)

    assert events_equivalent(absent, explicit_null)


@pytest.mark.parametrize(
    "change",
    [
        {"confidence": 0.5},
        {"ts_ms": 2001},
        {"camera_id": "door"},
        {"state": "occupied"},
        {"reason": "guests_seated"},
    ],
)
def test_any_business_difference_breaks_equivalence(change: dict[str, Any]) -> None:
    assert not events_equivalent(table_state("t_1"), table_state("t_1", **change))


def test_producer_duration_is_part_of_the_content() -> None:
    assert not events_equivalent(cleaning_opened(), cleaning_opened(duration_ms=45_000))


# --- prepare_event_batch ---------------------------------------------------------------


def test_batch_is_deduplicated_and_sorted_by_event_id() -> None:
    events = [table_state("t_c"), table_state("t_a"), table_state("t_b"), table_state("t_a")]

    batch = prepare_event_batch("demo1", events)

    assert batch.received == 4
    assert [event.event_id for event in batch.unique_events] == ["t_a", "t_b", "t_c"]


def test_empty_batch() -> None:
    batch = prepare_event_batch("demo1", [])

    assert batch.received == 0
    assert batch.unique_events == ()


def test_conflicting_duplicate_inside_batch_is_rejected() -> None:
    events = [table_state("t_a"), table_state("t_b"), table_state("t_a", confidence=0.2)]

    with pytest.raises(EventConflictError) as excinfo:
        prepare_event_batch("demo1", events)

    assert excinfo.value.event_ids == ("t_a",)
    assert excinfo.value.scope == "batch"
    assert excinfo.value.run_id == "demo1"


def test_events_of_another_run_are_rejected() -> None:
    events = [table_state("t_a"), table_state("t_b", run_id="demo2")]

    with pytest.raises(EventRunMismatchError) as excinfo:
        prepare_event_batch("demo1", events)

    assert excinfo.value.event_ids == ("t_b",)
    assert "demo1" in str(excinfo.value)


def test_mismatch_is_checked_before_conflicts() -> None:
    events = [table_state("t_a"), table_state("t_a", run_id="demo2", confidence=0.1)]

    with pytest.raises(EventRunMismatchError):
        prepare_event_batch("demo1", events)


# --- Conflicts against stored events -----------------------------------------------------


def test_identical_stored_events_are_not_conflicts() -> None:
    incoming = [table_state("t_a"), cleaning_opened()]
    stored = {event.event_id: event for event in incoming}

    assert find_conflicting_event_ids(incoming, stored) == ()


def test_changed_stored_events_are_conflicts() -> None:
    incoming = [table_state("t_b", confidence=0.4), table_state("t_a"), cleaning_opened()]
    stored = {
        "t_a": table_state("t_a"),
        "t_b": table_state("t_b"),
        cleaning_opened().event_id: cleaning_opened(duration_ms=1),
    }

    conflicts = find_conflicting_event_ids(incoming, stored)

    assert conflicts == tuple(sorted(("t_b", cleaning_opened().event_id)))


def test_events_missing_from_storage_are_not_reported() -> None:
    assert find_conflicting_event_ids([table_state("t_new")], {}) == ()


def test_conflict_message_lists_identifiers_only() -> None:
    error = EventConflictError("demo1", tuple(f"e{i}" for i in range(25)), scope="stored")

    message = str(error)

    assert "25 event_id(s)" in message
    assert "e0" in message
    assert "(+15 more)" in message


# --- Result ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("received", "inserted", "duplicates"), [(11, 11, 0), (11, 0, 11), (5, 3, 2)]
)
def test_ingestion_result_counts(received: int, inserted: int, duplicates: int) -> None:
    result = IngestionResult(run_id="demo1", received=received, inserted=inserted)

    assert result.duplicates == duplicates
