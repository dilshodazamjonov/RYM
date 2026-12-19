"""Stage 4B engineering checks: determinism, isolation, input validation, CLI, contracts."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from delever_visitors.domain.events import EnteredEvent, deduplication_key, parse_event_json
from delever_visitors.domain.identifiers import make_visitor_event_id
from delever_visitors.domain.tracks import TrackedFrameRecord, dump_tracked_frame_record
from delever_visitors.vision.visitor_events.cli import main
from delever_visitors.vision.visitor_events.config import load_camera_config
from delever_visitors.vision.visitor_events.engine import VisitorEventEngine
from delever_visitors.vision.visitor_events.errors import (
    VisitorEventsInputError,
    VisitorEventsOutputExistsError,
)
from delever_visitors.vision.visitor_events.export import (
    OUTPUT_FILES,
    process_tracking_file,
    read_tracking_records,
)
from delever_visitors.vision.visitor_events.synthetic import Scene, run_engine

FIXTURE = Path(__file__).parents[1] / "fixtures" / "visitor_events" / "synthetic_camera.json"
CONFIG = load_camera_config(FIXTURE)


def busy_scene() -> Scene:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (2000, 0.5, 0.24),
            (4000, 0.5, 0.45),
            (5000, 0.45, 0.62),
            (14_000, 0.45, 0.62),
            (15_000, 0.18, 0.6),
            (21_000, 0.18, 0.6),
            (23_000, 0.5, 0.45),
            (25_000, 0.5, 0.24),
            (27_000, 0.5, 0.24),
        ],
    )
    scene.add("SYN1-2", [(0, 0.7, 0.85), (27_000, 0.72, 0.86)])
    scene.add(
        "SYN1-3", [(3000, 0.45, 0.24), (5000, 0.45, 0.5), (10_000, 0.72, 0.5), (12_000, 0.72, 0.5)]
    )
    return scene


def write_tracking(
    tmp: Path,
    records: list[TrackedFrameRecord],
    *,
    status: str | None,
    run: str = "syn_trk",
    camera: str = "SYN1",
) -> Path:
    tracks = tmp / "tracks" / run / f"{camera}.jsonl"
    tracks.parent.mkdir(parents=True, exist_ok=True)
    tracks.write_text(
        "".join(dump_tracked_frame_record(r) + "\n" for r in records), encoding="utf-8"
    )
    if status is not None:
        report = tmp / "reports" / run / f"{camera}.tracking.json"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"status": status, "parameters": {"x": 1}}), encoding="utf-8")
    return tracks


def process(tmp: Path, tracks: Path, run_id: str = "syn_ve", **kwargs: bool) -> Path:
    result = process_tracking_file(
        tracks_path=tracks,
        config=CONFIG,
        config_path=FIXTURE,
        run_id=run_id,
        output_root=tmp / "out",
        **kwargs,
    )
    return result.directory


# --- Determinism and isolation -----------------------------------------------------------


def test_outputs_are_deterministic(tmp_path: Path) -> None:
    records = busy_scene().records(end_ms=27_000)
    tracks = write_tracking(tmp_path, records, status="completed")
    first = process(tmp_path, tracks, run_id="det_a")
    second = process(tmp_path, tracks, run_id="det_a", overwrite=True)
    snapshot_a = {name: (first / name).read_text() for name in OUTPUT_FILES}
    third = process(tmp_path, tracks, run_id="det_a", overwrite=True)
    assert second == third
    for name in OUTPUT_FILES:
        assert (third / name).read_text() == snapshot_a[name], name
    assert (first / "events.jsonl").read_text().strip()  # non-trivial


def test_run_isolation_changes_ids_and_directories(tmp_path: Path) -> None:
    records = busy_scene().records(end_ms=27_000)
    tracks = write_tracking(tmp_path, records, status="completed")
    a = process(tmp_path, tracks, run_id="run_a")
    b = process(tmp_path, tracks, run_id="run_b")
    assert a != b
    events_a = [parse_event_json(x) for x in (a / "events.jsonl").read_text().splitlines()]
    events_b = [parse_event_json(x) for x in (b / "events.jsonl").read_text().splitlines()]
    assert {e.run_id for e in events_a} == {"run_a"}
    assert {e.event_id for e in events_a}.isdisjoint({e.event_id for e in events_b})


def test_camera_mismatch_is_rejected() -> None:
    scene = Scene(camera_id="G421")
    scene.add("G421-1", [(0, 0.5, 0.5), (1000, 0.5, 0.5)])
    engine = VisitorEventEngine(CONFIG, run_id="x")
    with pytest.raises(VisitorEventsInputError, match="does not match configuration camera"):
        engine.process(scene.records(end_ms=1000)[0])


def test_mixed_tracking_runs_are_rejected() -> None:
    a = Scene(run_id="trk_a").records(end_ms=100)
    b = Scene(run_id="trk_b").records(start_ms=200, end_ms=300)
    engine = VisitorEventEngine(CONFIG, run_id="x")
    engine.process(a[0])
    with pytest.raises(VisitorEventsInputError, match="several tracking runs"):
        engine.process(b[0])


def test_duplicate_and_unordered_records_are_rejected() -> None:
    records = Scene().records(end_ms=500)
    engine = VisitorEventEngine(CONFIG, run_id="x")
    engine.process(records[0])
    engine.process(records[1])
    with pytest.raises(VisitorEventsInputError, match="strictly increase"):
        engine.process(records[1])


# --- Inputs ------------------------------------------------------------------------------


def test_empty_input_produces_empty_outputs_and_a_report(tmp_path: Path) -> None:
    tracks = write_tracking(tmp_path, [], status="completed")
    directory = process(tmp_path, tracks)
    for name in OUTPUT_FILES:
        assert (directory / name).read_text() == ""
    report = json.loads((directory / "report.json").read_text())
    assert report["status"] == "completed"
    assert "the tracking input contained no records" in report["warnings"]


def test_malformed_lines_are_rejected_with_line_number(tmp_path: Path) -> None:
    records = Scene().records(end_ms=300)
    tracks = write_tracking(tmp_path, records, status="completed")
    with tracks.open("a", encoding="utf-8") as handle:
        handle.write('{"schema_version": "2.0"}\n')
    with pytest.raises(VisitorEventsInputError, match=r"SYN1\.jsonl:5:"):
        list(read_tracking_records(tracks))
    tracks.write_text("not json\n", encoding="utf-8")
    with pytest.raises(VisitorEventsInputError, match=":1:"):
        list(read_tracking_records(tracks))
    # A failed run leaves only the partial directory with a failed report.
    with pytest.raises(VisitorEventsInputError):
        process(tmp_path, tracks)
    partial = tmp_path / "out" / "visitor_events" / "syn_ve" / "SYN1.partial"
    assert json.loads((partial / "report.json").read_text())["status"] == "failed"
    assert not (tmp_path / "out" / "visitor_events" / "syn_ve" / "SYN1").exists()


def test_invalid_coordinates_are_rejected(tmp_path: Path) -> None:
    record = json.loads(dump_tracked_frame_record(busy_scene().records(end_ms=0)[0]))
    record["tracks"][0]["bbox"]["x_max"] = 1.4
    tracks = tmp_path / "bad.jsonl"
    tracks.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(VisitorEventsInputError, match="bbox"):
        list(read_tracking_records(tracks))


def test_partial_and_unverified_inputs_are_refused(tmp_path: Path) -> None:
    records = Scene().records(end_ms=300)
    partial = tmp_path / "G.jsonl.partial"
    partial.write_text("", encoding="utf-8")
    with pytest.raises(VisitorEventsInputError, match="partial"):
        process(tmp_path, partial)
    unverified = write_tracking(tmp_path, records, status=None, run="no_report")
    with pytest.raises(VisitorEventsInputError, match="not verified"):
        process(tmp_path, unverified)
    failed = write_tracking(tmp_path, records, status="failed", run="failed_run")
    with pytest.raises(VisitorEventsInputError, match="'failed'"):
        process(tmp_path, failed)
    assert process(tmp_path, unverified, allow_unverified_input=True).is_dir()


def test_existing_output_is_not_overwritten(tmp_path: Path) -> None:
    tracks = write_tracking(tmp_path, Scene().records(end_ms=300), status="completed")
    process(tmp_path, tracks)
    with pytest.raises(VisitorEventsOutputExistsError):
        process(tmp_path, tracks)


# --- Streaming and bounded state ---------------------------------------------------------


def test_streaming_outputs_before_finish_and_bounded_state() -> None:
    scene = Scene()
    for i in range(40):  # 40 short-lived tracks one after another
        t = 1000 + i * 2000
        scene.add(f"SYN1-{i + 1}", [(t, 0.72, 0.5), (t + 1500, 0.72, 0.5)])
    engine = VisitorEventEngine(CONFIG, run_id="stream")
    sessions_before_finish = 0
    peak = 0
    for record in scene.records(end_ms=90_000):
        sessions_before_finish += len(engine.process(record).sessions)
        peak = max(peak, engine.stats.peak_active_tracks)
    assert sessions_before_finish >= 35  # closed as they expire, not at the end
    assert peak <= 5
    assert len(engine.finish().sessions) <= 5


def test_engine_rejects_input_after_finish() -> None:
    engine = VisitorEventEngine(CONFIG, run_id="x")
    engine.finish()
    with pytest.raises(RuntimeError):
        engine.process(Scene().records(end_ms=0)[0])


# --- Contract compatibility ----------------------------------------------------------------


def test_events_are_valid_existing_domain_events(tmp_path: Path) -> None:
    tracks = write_tracking(tmp_path, busy_scene().records(end_ms=27_000), status="completed")
    directory = process(tmp_path, tracks, run_id="compat")
    lines = (directory / "events.jsonl").read_text().splitlines()
    events = [parse_event_json(line) for line in lines]
    assert {e.type for e in events} >= {"entered", "exited", "cashier_visited"}
    assert all(e.schema_version == "1.0" for e in events)
    assert all(e.source.value == "visitor_pipeline" for e in events)
    keys = [deduplication_key(e) for e in events]
    assert len(keys) == len(set(keys))
    for event in events:
        assert isinstance(event.ts_ms, int)
        if isinstance(event, EnteredEvent):
            assert event.event_id == make_visitor_event_id(
                run_id="compat",
                camera_id="SYN1",
                track_id=event.track_id,
                event_type="entered",
                ts_ms=event.ts_ms,
                zone_id=event.zone_id,
            )


def test_report_exposes_numerators_denominators_and_provenance(tmp_path: Path) -> None:
    tracks = write_tracking(tmp_path, busy_scene().records(end_ms=27_000), status="completed")
    directory = process(tmp_path, tracks, run_id="rep")
    report = json.loads((directory / "report.json").read_text())
    rate = report["counts"]["observed_counter_interaction_rate"]
    assert set(rate) >= {"numerator", "denominator", "value", "definition"}
    assert rate["numerator"] == 1
    assert rate["denominator"] == 1
    assert report["counts"]["confirmed_entries"] == 2
    assert report["counts"]["confirmed_exits"] == 1
    assert report["input"]["tracking_report_status"] == "completed"
    assert len(report["input"]["tracks_sha256"]) == 64
    assert report["effective_config"]["camera_id"] == "SYN1"
    assert report["durations"]["completed_visit"]["count"] == 1
    assert "not a purchase" in report["interpretation"]


# --- CLI ---------------------------------------------------------------------------------


def test_cli_validate_process_summarize(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate-config", "--config", str(FIXTURE)]) == 0
    tracks = write_tracking(tmp_path, busy_scene().records(end_ms=27_000), status="completed")
    args = [
        "process",
        "--tracks",
        str(tracks),
        "--config",
        str(FIXTURE),
        "--run-id",
        "cli_run",
        "--output-dir",
        str(tmp_path / "out"),
    ]
    assert main(args) == 0
    assert main(args) == 4  # refuses to overwrite
    capsys.readouterr()
    assert (
        main(
            [
                "summarize",
                "--run-id",
                "cli_run",
                "--camera-id",
                "SYN1",
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["confirmed_entries"] == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert main(["validate-config", "--config", str(bad)]) == 3


def test_package_import_loads_no_heavy_library() -> None:
    code = (
        "import sys, delever_visitors.vision.visitor_events.cli, "
        "delever_visitors.vision.visitor_events.engine; "
        "print('\\n'.join(sorted(sys.modules)))"
    )
    loaded = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    ).stdout.split()
    heavy = {"cv2", "numpy", "torch", "ultralytics", "sqlalchemy", "fastapi", "psycopg"}
    assert not {name.split(".")[0] for name in loaded} & heavy


def test_engine_runs_on_synthetic_scene_helper() -> None:
    batch, engine = run_engine(CONFIG, busy_scene().records(end_ms=27_000))
    assert engine.metrics.entries_counted == 2
    assert batch.queue_samples
