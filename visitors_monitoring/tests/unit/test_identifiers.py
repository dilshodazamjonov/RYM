import re
from typing import Any

import pytest

from delever_visitors.domain.events import EnteredEvent
from delever_visitors.domain.identifiers import make_visitor_event_id


def visitor_id(**overrides: Any) -> str:
    arguments: dict[str, Any] = {
        "run_id": "demo1",
        "camera_id": "door",
        "track_id": "P03",
        "event_type": "entered",
        "ts_ms": 12_000,
        "zone_id": "entrance_line",
    }
    arguments.update(overrides)
    return make_visitor_event_id(**arguments)


def test_visitor_event_id_is_deterministic() -> None:
    assert visitor_id() == visitor_id()


def test_visitor_event_id_format() -> None:
    assert re.fullmatch(r"v_P03_12000_[0-9a-f]{10}", visitor_id())


@pytest.mark.parametrize(
    "overrides",
    [
        {"run_id": "demo2"},
        {"camera_id": "hall"},
        {"track_id": "P04"},
        {"event_type": "exited"},
        {"ts_ms": 12_001},
        {"zone_id": "side_door_line"},
        {"zone_id": None},
    ],
)
def test_each_input_changes_the_identifier(overrides: dict[str, Any]) -> None:
    assert visitor_id(**overrides) != visitor_id()


def test_repeated_crossings_by_one_track_are_distinct() -> None:
    first_entry = visitor_id(ts_ms=12_000)
    second_entry = visitor_id(ts_ms=305_000)

    assert first_entry != second_entry


def test_simultaneous_crossings_by_different_tracks_are_distinct() -> None:
    assert visitor_id(track_id="P03") != visitor_id(track_id="P07")


def test_identifier_is_a_valid_event_id() -> None:
    event_id = visitor_id()

    event = EnteredEvent(
        event_id=event_id,
        run_id="demo1",
        camera_id="door",
        ts_ms=12_000,
        track_id="P03",
        zone_id="entrance_line",
    )

    assert event.event_id == event_id


@pytest.mark.parametrize(
    "overrides",
    [{"ts_ms": -1}, {"run_id": ""}, {"camera_id": ""}, {"track_id": ""}],
)
def test_invalid_identifier_inputs(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="must be non-"):
        visitor_id(**overrides)
