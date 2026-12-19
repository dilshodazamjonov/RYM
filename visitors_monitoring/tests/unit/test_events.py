import json
import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.domain.events import (
    SCHEMA_VERSION,
    CashierVisitedEvent,
    CleaningOpenedEvent,
    CleaningResolvedEvent,
    EnteredEvent,
    Event,
    EventSource,
    ExitedEvent,
    PotentialLocationIssueEvent,
    ReviewNeededEvent,
    TableStateEvent,
    TrackLostEvent,
    deduplication_key,
    dump_event_json,
    parse_event,
    parse_event_json,
)
from delever_visitors.domain.tables import TableState


def visitor_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "v_P03_12000_0a1b2c3d4e",
        "run_id": "demo1",
        "camera_id": "door",
        "ts_ms": 12_000,
        "type": "entered",
        "track_id": "P03",
    }
    payload.update(overrides)
    return payload


def table_state_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "t_T04_31000_325441e4ad",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 31_000,
        "type": "table_state",
        "table_id": "T04",
        "state": "dirty",
    }
    payload.update(overrides)
    return payload


def cleaning_payload(event_type: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "c_T04_76000_d9e4a33635",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 76_000,
        "type": event_type,
        "table_id": "T04",
        "incident_id": "inc_T04_76000_d086020f",
        "duration_ms": 60_000,
    }
    payload.update(overrides)
    return payload


def location_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "a_T02_300000_abcdef0123",
        "run_id": "demo1",
        "camera_id": "hall",
        "ts_ms": 300_000,
        "type": "potential_location_issue",
        "table_id": "T02",
        "opportunity_count": 5,
        "selection_count": 0,
    }
    payload.update(overrides)
    return payload


# --- Visitor events -------------------------------------------------------------


@pytest.mark.parametrize(
    ("event_type", "model"),
    [
        ("entered", EnteredEvent),
        ("exited", ExitedEvent),
        ("cashier_visited", CashierVisitedEvent),
        ("track_lost", TrackLostEvent),
    ],
)
def test_valid_visitor_events(event_type: str, model: type[Event]) -> None:
    event = parse_event(visitor_payload(type=event_type))

    assert isinstance(event, model)
    assert event.schema_version == SCHEMA_VERSION
    assert event.source is EventSource.VISITOR_PIPELINE


def test_visitor_event_constructed_directly() -> None:
    event = EnteredEvent(
        event_id="v1", run_id="demo1", camera_id="door", ts_ms=12_000, track_id="P03"
    )

    assert event.type == "entered"
    assert event.track_id == "P03"
    assert event.zone_id is None


def test_visitor_event_requires_track_id() -> None:
    payload = visitor_payload()
    del payload["track_id"]

    with pytest.raises(ValidationError, match="track_id"):
        parse_event(payload)


def test_visitor_event_rejects_table_fields() -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(table_id="T04"))


def test_visitor_event_rejects_foreign_source() -> None:
    with pytest.raises(ValidationError, match="source"):
        parse_event(visitor_payload(source="table_pipeline"))


def test_visitor_fixture_file_parses(fixtures_dir: Path) -> None:
    lines = (fixtures_dir / "visitor_events.jsonl").read_text(encoding="utf-8").splitlines()

    events = [parse_event_json(line) for line in lines if line.strip()]

    expected_types = ["entered", "cashier_visited", "exited", "track_lost"]
    assert [event.type for event in events] == expected_types


# --- Table state events -------------------------------------------------------------


def test_valid_table_state_event_with_optional_fields() -> None:
    event = parse_event(
        table_state_payload(
            prev_state="occupied",
            confidence=0.9,
            reason="departure_with_items",
            snapshot_path="snapshots/demo1_hall_T04_dirty.jpg",
        )
    )

    assert isinstance(event, TableStateEvent)
    assert event.state is TableState.DIRTY
    assert event.prev_state is TableState.OCCUPIED
    assert event.source is EventSource.TABLE_PIPELINE
    assert event.snapshot_path == "snapshots/demo1_hall_T04_dirty.jpg"


def test_table_state_accepts_unknown_state() -> None:
    event = parse_event(table_state_payload(state="unknown", prev_state="clear"))

    assert isinstance(event, TableStateEvent)
    assert event.state is TableState.UNKNOWN


def test_table_state_requires_state() -> None:
    payload = table_state_payload()
    del payload["state"]

    with pytest.raises(ValidationError, match="state"):
        parse_event(payload)


@pytest.mark.parametrize("state", ["messy", "unoccupied_clean", "", "CLEAR"])
def test_table_state_rejects_invalid_state(state: str) -> None:
    with pytest.raises(ValidationError):
        parse_event(table_state_payload(state=state))


def test_table_state_rejects_identical_prev_state() -> None:
    with pytest.raises(ValidationError, match="prev_state"):
        parse_event(table_state_payload(state="dirty", prev_state="dirty"))


def test_table_state_rejects_cleaning_fields() -> None:
    with pytest.raises(ValidationError):
        parse_event(table_state_payload(incident_id="inc_1"))


# --- Cleaning and review events -----------------------------------------------------


@pytest.mark.parametrize(
    ("event_type", "model"),
    [
        ("cleaning_opened", CleaningOpenedEvent),
        ("cleaning_resolved", CleaningResolvedEvent),
        ("review_needed", ReviewNeededEvent),
    ],
)
def test_valid_cleaning_events(event_type: str, model: type[Event]) -> None:
    event = parse_event(
        cleaning_payload(
            event_type,
            confidence=1.0,
            reason="dirty_threshold_exceeded",
            snapshot_path="snapshots/demo1_hall_T04_dirty.jpg",
        )
    )

    assert isinstance(event, model)
    assert isinstance(event, CleaningOpenedEvent | CleaningResolvedEvent | ReviewNeededEvent)
    assert event.incident_id == "inc_T04_76000_d086020f"
    assert event.duration_ms == 60_000


@pytest.mark.parametrize("event_type", ["cleaning_opened", "cleaning_resolved", "review_needed"])
def test_cleaning_events_require_incident_id(event_type: str) -> None:
    payload = cleaning_payload(event_type)
    del payload["incident_id"]

    with pytest.raises(ValidationError, match="incident_id"):
        parse_event(payload)


@pytest.mark.parametrize("event_type", ["cleaning_opened", "cleaning_resolved"])
def test_opened_and_resolved_require_duration(event_type: str) -> None:
    payload = cleaning_payload(event_type)
    del payload["duration_ms"]

    with pytest.raises(ValidationError, match="duration_ms"):
        parse_event(payload)


def test_review_needed_duration_is_optional() -> None:
    payload = cleaning_payload("review_needed")
    del payload["duration_ms"]

    event = parse_event(payload)

    assert isinstance(event, ReviewNeededEvent)
    assert event.duration_ms is None


@pytest.mark.parametrize("duration", [-1, 1.5, "60000", True])
def test_cleaning_rejects_invalid_duration(duration: object) -> None:
    with pytest.raises(ValidationError):
        parse_event(cleaning_payload("cleaning_opened", duration_ms=duration))


def test_cleaning_event_rejects_table_state_fields() -> None:
    with pytest.raises(ValidationError):
        parse_event(cleaning_payload("cleaning_opened", state="dirty"))


def test_cleaning_event_requires_table_id() -> None:
    payload = cleaning_payload("cleaning_resolved")
    del payload["table_id"]

    with pytest.raises(ValidationError, match="table_id"):
        parse_event(payload)


# --- Potential location issue -------------------------------------------------------


def test_valid_potential_location_issue() -> None:
    event = parse_event(location_payload())

    assert isinstance(event, PotentialLocationIssueEvent)
    assert event.source is EventSource.ANALYTICS
    assert event.opportunity_count == 5
    assert event.selection_count == 0


def test_potential_location_issue_allows_table_pipeline_source() -> None:
    event = parse_event(location_payload(source="table_pipeline"))

    assert event.source is EventSource.TABLE_PIPELINE


@pytest.mark.parametrize(
    "overrides",
    [
        {"selection_count": 6},
        {"opportunity_count": 0, "selection_count": 0},
        {"selection_count": -1},
        {"opportunity_count": 5.0},
        {"source": "visitor_pipeline"},
    ],
)
def test_invalid_potential_location_issue(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse_event(location_payload(**overrides))


@pytest.mark.parametrize("field", ["table_id", "opportunity_count", "selection_count"])
def test_potential_location_issue_required_fields(field: str) -> None:
    payload = location_payload()
    del payload[field]

    with pytest.raises(ValidationError, match=field):
        parse_event(payload)


# --- Common fields ------------------------------------------------------------------


def test_unknown_event_type_is_rejected() -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(type="purchase_confirmed"))


@pytest.mark.parametrize("field", ["event_id", "run_id", "camera_id", "ts_ms", "type"])
def test_missing_common_field(field: str) -> None:
    payload = visitor_payload()
    del payload[field]

    with pytest.raises(ValidationError):
        parse_event(payload)


@pytest.mark.parametrize("field", ["event_id", "run_id", "camera_id", "track_id"])
@pytest.mark.parametrize("value", ["", " ", "P 03", None, 3])
def test_invalid_identifiers(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(**{field: value}))


@pytest.mark.parametrize("identifier", ["P03", "T04", "demo1", "inc_T04_76000_d086020f"])
def test_non_uuid_identifiers_are_accepted(identifier: str) -> None:
    event = parse_event(visitor_payload(run_id=identifier, track_id=identifier))

    assert event.run_id == identifier


@pytest.mark.parametrize("ts_ms", [-1, 1000.5, 1000.0, "1000", True])
def test_invalid_timestamps(ts_ms: object) -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(ts_ms=ts_ms))


def test_zero_timestamp_is_valid() -> None:
    assert parse_event(visitor_payload(ts_ms=0)).ts_ms == 0


@pytest.mark.parametrize("confidence", [0.0, 1.0, 0, 1, 0.5])
def test_confidence_boundaries_accepted(confidence: float) -> None:
    event = parse_event(visitor_payload(confidence=confidence))

    assert event.confidence == pytest.approx(float(confidence))


@pytest.mark.parametrize("confidence", [-0.001, 1.001, math.nan, math.inf, True, "high"])
def test_confidence_out_of_range_rejected(confidence: object) -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(confidence=confidence))


def test_unsupported_schema_version_rejected() -> None:
    with pytest.raises(ValidationError):
        parse_event(visitor_payload(schema_version="2.0"))


# --- Serialisation ------------------------------------------------------------------


ROUND_TRIP_PAYLOADS = [
    visitor_payload(confidence=0.91, zone_id="entrance_line"),
    visitor_payload(type="track_lost"),
    table_state_payload(prev_state="occupied", confidence=1.0, reason="departure_with_items"),
    cleaning_payload("cleaning_opened", snapshot_path="snapshots/demo1_hall_T04_dirty.jpg"),
    cleaning_payload("cleaning_resolved", duration_ms=98_000),
    cleaning_payload("review_needed", reason="reoccupied_before_clearing"),
    location_payload(reason="passed_over_5_times"),
]


@pytest.mark.parametrize("payload", ROUND_TRIP_PAYLOADS)
def test_json_round_trip_preserves_values(payload: dict[str, Any]) -> None:
    event = parse_event(payload)

    serialised = dump_event_json(event)
    restored = parse_event_json(serialised)

    assert restored == event
    assert "\n" not in serialised
    decoded = json.loads(serialised)
    for key, value in payload.items():
        assert decoded[key] == value


def test_serialisation_omits_unset_optionals() -> None:
    decoded = json.loads(dump_event_json(parse_event(table_state_payload())))

    assert "prev_state" not in decoded
    assert "confidence" not in decoded
    assert decoded["schema_version"] == SCHEMA_VERSION
    assert decoded["source"] == "table_pipeline"


def test_deduplication_key_is_run_and_event_id() -> None:
    event = parse_event(visitor_payload())

    assert deduplication_key(event) == ("demo1", "v_P03_12000_0a1b2c3d4e")
