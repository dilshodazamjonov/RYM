"""Stage 4B events.jsonl adapter and the table camera-config adapter (no database)."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.events import dump_event_json
from delever_visitors.integrations.table_camera_config import (
    parse_camera_config,
    read_camera_config,
)
from delever_visitors.integrations.visitor_events_jsonl import (
    iter_visitor_events,
    parse_visitor_event_line,
    read_visitor_events_jsonl,
)

SYNTHETIC = "analytics/syn_visitors_s5b/G900"
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OTABEK_CONFIG = REPOSITORY_ROOT / "unoccupied_tables" / "configs" / "sample_camera_hall.json"


def record(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "1.0",
        "event_id": "v_G900-1_4000_aaaaaaaaaa",
        "run_id": "r1",
        "camera_id": "G900",
        "ts_ms": 4000,
        "source": "visitor_pipeline",
        "track_id": "G900-1",
        "zone_id": "door_a",
        "type": "entered",
    }
    base.update(changes)
    return {key: value for key, value in base.items() if value is not None}


def line(**changes: Any) -> str:
    return json.dumps(record(**changes))


@pytest.fixture
def output_dir(tmp_path: Path, fixtures_dir: Path) -> Path:
    """A writable copy of the synthetic completed output directory."""
    target = tmp_path / "syn_visitors_s5b" / "G900"
    shutil.copytree(fixtures_dir / SYNTHETIC, target)
    return target


# --- Records -------------------------------------------------------------------------------


def test_valid_record_keeps_every_value() -> None:
    event = parse_visitor_event_line(line(confidence=0.9))

    assert json.loads(dump_event_json(event)) == record(confidence=0.9)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", "invalid JSON"),
        ("[1, 2]", "expected a JSON object"),
        ('{"a": 1, "a": 2}', "duplicate key"),
        (line(ts_ms=float("nan")), "non-standard JSON constant"),
        (line(schema_version="2.0"), "incompatible schema_version"),
        (line(type="table_state"), "unsupported event type"),
        (line(type="session"), "unsupported event type"),
        (line(source="table_pipeline"), "source"),
        (line(ts_ms=4000.0), "ts_ms"),
        (line(track_id="has space"), "track_id"),
        (json.dumps({**record(), "extra": 1}), "extra"),
    ],
)
def test_malformed_records_are_rejected_with_line_numbers(text: str, message: str) -> None:
    with pytest.raises(ExternalEventFormatError, match=message) as caught:
        parse_visitor_event_line(text, line_number=7, source_name="events.jsonl")

    assert str(caught.value).startswith("events.jsonl:7: ")


def test_missing_fields_are_listed() -> None:
    data = record()
    del data["schema_version"], data["track_id"]

    with pytest.raises(ExternalEventFormatError, match="schema_version, track_id"):
        parse_visitor_event_line(json.dumps(data))


def test_mixed_run_ids_are_rejected() -> None:
    lines = [line(), "", line(event_id="v_2", run_id="r2")]

    with pytest.raises(ExternalEventFormatError, match=r"<lines>:3: run_id 'r2' differs"):
        iter_visitor_events(lines)


def test_unexpected_run_id_is_rejected() -> None:
    with pytest.raises(ExternalEventFormatError, match="expected run"):
        iter_visitor_events([line()], expected_run_id="other")


# --- Files ---------------------------------------------------------------------------------


def test_synthetic_fixture_reads_completely(output_dir: Path) -> None:
    events = read_visitor_events_jsonl(output_dir / "events.jsonl")

    assert len(events) == 10
    assert {e.run_id for e in events} == {"syn_visitors_s5b"}
    assert [e.type for e in events].count("entered") == 4


def test_partial_output_directories_are_refused(output_dir: Path) -> None:
    partial = output_dir.with_name("G900.partial")
    output_dir.rename(partial)

    with pytest.raises(ExternalEventFormatError, match="unfinished"):
        read_visitor_events_jsonl(partial / "events.jsonl")


def test_failed_report_is_refused(output_dir: Path) -> None:
    report = output_dir / "report.json"
    report.write_text(json.dumps({**json.loads(report.read_text()), "status": "failed"}))

    with pytest.raises(ExternalEventFormatError, match="not 'completed'"):
        read_visitor_events_jsonl(output_dir / "events.jsonl")


def test_report_run_must_match_the_requested_run(output_dir: Path) -> None:
    with pytest.raises(ExternalEventFormatError, match=r"report\.json names run"):
        read_visitor_events_jsonl(output_dir / "events.jsonl", expected_run_id="other")


def test_records_must_match_the_report_camera(output_dir: Path) -> None:
    path = output_dir / "events.jsonl"
    lines = path.read_text().splitlines()
    lines[3] = lines[3].replace('"camera_id":"G900"', '"camera_id":"G901"')
    path.write_text("\n".join(lines) + "\n")

    with pytest.raises(ExternalEventFormatError, match=r":4: camera_id 'G901' differs"):
        read_visitor_events_jsonl(path)


def test_analytical_files_are_refused(output_dir: Path) -> None:
    sessions = output_dir / "sessions.jsonl"
    sessions.write_text("")

    with pytest.raises(ExternalEventFormatError, match="analytical file"):
        read_visitor_events_jsonl(sessions)


def test_file_without_report_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text("\ufeff" + line() + "\n\n")

    assert len(read_visitor_events_jsonl(path)) == 1


def test_empty_events_file(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text("")

    assert read_visitor_events_jsonl(path) == []


# --- Camera configuration -------------------------------------------------------------------


def config(**changes: Any) -> str:
    document: dict[str, Any] = {
        "schema_version": "1.0",
        "camera_id": "hall",
        "tables": [
            {
                "table_id": "T01",
                "zone": "window",
                "seat_count": 4,
                "excluded": False,
                "monitor_dirty": False,
                "table_outline": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.2]],
                "seat_zones": [{"seat_id": "T01_A", "polygon": [[0, 0], [0.1, 0], [0.1, 0.1]]}],
            },
            {"table_id": "T02", "zone": "center", "seat_count": 2},
        ],
        "thresholds": {"cleaning_alert_delay_ms": 60000},
    }
    document.update(changes)
    return json.dumps(document)


def test_camera_config_keeps_inventory_monitoring_and_geometry_only() -> None:
    inventory = parse_camera_config(config(), source_name="/x/y/cfg.json")

    assert inventory.camera_id == "hall"
    assert inventory.source == "cfg.json"  # file name only, no absolute path
    assert [(t.table_id, t.zone, t.seat_count, t.excluded) for t in inventory.tables] == [
        ("T01", "window", 4, False),
        ("T02", "center", 2, False),
    ]
    t01, t02 = inventory.tables
    # Stage 8B: monitoring settings and normalised geometry are kept; thresholds are not.
    assert t01.monitor_dirty is False
    assert t01.table_outline == ((0.1, 0.1), (0.3, 0.1), (0.3, 0.2))
    assert t01.seat_zones is not None
    assert t01.seat_zones[0].seat_id == "T01_A"
    assert (t02.monitor_dirty, t02.table_outline, t02.seat_zones) == (True, None, None)
    assert "thresholds" not in inventory.model_dump()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (config(schema_version="2.0"), "schema_version"),
        (config(camera_id=None), "camera_id"),
        (config(tables={}), "'tables' must be a list"),
        (config(tables=[{"table_id": "T1", "seat_count": "4"}]), "tables\\[0\\]"),
        (config(tables=[{"table_id": "T1"}, {"table_id": "T1"}]), "unique"),
        (config(tables=[{"table_id": "T1", "table_outline": [[0.1, 0.1]]}]), "tables\\[0\\]"),
        (
            config(tables=[{"table_id": "T1", "table_outline": [[0, 0], [1.5, 0], [0, 1]]}]),
            "tables\\[0\\]",
        ),
        ("[]", "expected a JSON object"),
    ],
)
def test_invalid_camera_configs_are_rejected(text: str, message: str) -> None:
    with pytest.raises(ExternalEventFormatError, match=message):
        parse_camera_config(text, source_name="cfg.json")


@pytest.mark.skipif(not OTABEK_CONFIG.is_file(), reason="Otabek's camera config is not present")
def test_otabeks_sample_camera_config() -> None:
    inventory = read_camera_config(OTABEK_CONFIG)

    assert inventory.camera_id == "hall"
    assert [(t.table_id, t.zone, t.seat_count) for t in inventory.tables] == [
        ("T01", "window", 4),
        ("T02", "center", 2),
        ("T04", "window", 4),
    ]
