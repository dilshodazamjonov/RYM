"""Producer contract 1.1 (handoff/INTEGRATION_CONTRACT.md).

* switching dirty monitoring off emits `cleaning_dismissed`, never `cleaning_resolved`;
* timing fields: departure_ms, dirty_since_ms, clear_since_ms;
* review_needed ends the incident (no later resolution for it);
* exactly one alert and one outcome notification per incident;
* ts_ms = round(frame_index * 1000 / fps) and a run manifest naming the recording.

All observations are scripted; nothing here is camera inference.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from delever_vision.config import CameraConfig, StateMachineConfig, TableConfig
from delever_vision.events import TableEvent, TableState
from delever_vision.live_process import (
    build_run_manifest,
    event_to_live_notification,
    frame_index_ts_ms,
    run_live_table_process,
)
from delever_vision.state_machine import TableObservation, TableStateMachine

from test_live_process_and_reference import (  # type: ignore[import-not-found]
    DILSHOD_ALLOWED_KEYS,
    _make_config,
    _write_synthetic_video,
)

CFG = StateMachineConfig(
    occupied_enter_ms=2000,
    absence_grace_ms=3000,
    cleaning_alert_delay_ms=5000,
    clear_confirm_ms=2000,
    reoccupy_dirty_confirm_ms=2000,
    vote_window_size=2,
    seated_enter_votes=2,
    seated_exit_votes=0,
    items_enter_votes=2,
    items_exit_votes=0,
)


def run(steps: list[tuple[int, int, dict[str, bool]]]) -> TableStateMachine:
    """steps: (from_s, to_s, observation flags) at 1 Hz."""
    sm = TableStateMachine("syn_v11", "G421", "T03", config=CFG, initial_state=TableState.CLEAR)
    for start, end, flags in steps:
        for sec in range(start, end):
            sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.9, **flags))
    return sm


SEATED = {"seated_person_present": True, "person_in_table_area": True}
ITEMS = {"items_present": True}
EMPTY: dict[str, bool] = {}


def by_type(events: list[TableEvent], kind: str) -> list[TableEvent]:
    return [e for e in events if e.type == kind]


def test_timing_fields_on_a_full_cleaning() -> None:
    sm = run([(1, 6, SEATED), (6, 20, ITEMS), (20, 26, EMPTY)])

    occupied = [e for e in sm.events if e.type == "table_state" and e.state == TableState.OCCUPIED]
    assert len(occupied) == 1
    assert occupied[0].arrival_ms == occupied[0].ts_ms - CFG.occupied_enter_ms
    dirty = [e for e in sm.events if e.type == "table_state" and e.state == TableState.DIRTY]
    (opened,) = by_type(sm.events, "cleaning_opened")
    (resolved,) = by_type(sm.events, "cleaning_resolved")
    assert len(dirty) == 1
    assert dirty[0].departure_ms is not None
    assert dirty[0].departure_ms < dirty[0].ts_ms  # backdated by the absence grace
    assert opened.dirty_since_ms == dirty[0].departure_ms
    assert resolved.dirty_since_ms == opened.dirty_since_ms
    assert resolved.clear_since_ms is not None
    assert resolved.clear_since_ms < resolved.ts_ms
    assert resolved.duration_ms == resolved.clear_since_ms - resolved.dirty_since_ms
    assert opened.duration_ms <= opened.ts_ms - opened.dirty_since_ms


def test_disabling_monitoring_dismisses_and_never_resolves() -> None:
    sm = run([(1, 6, SEATED), (6, 16, ITEMS)])
    assert sm.open_incident is not None
    incident_id = sm.open_incident.incident_id

    emitted = sm.disable_dirty_status(16_000)

    assert [e.type for e in emitted] == ["cleaning_dismissed", "table_state"]
    dismissed, state = emitted
    assert dismissed.incident_id == incident_id
    assert dismissed.reason == state.reason == "dirty_monitoring_disabled"
    assert dismissed.dirty_since_ms is not None
    assert dismissed.duration_ms == 16_000 - dismissed.dirty_since_ms
    assert not by_type(sm.events, "cleaning_resolved")
    # Later items never reopen anything: monitoring stays off.
    for sec in range(17, 40):
        sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.9, items_present=True))
    assert sm.state == TableState.CLEAR
    assert len(by_type(sm.events, "cleaning_opened")) == 1


def test_reoccupation_ends_the_incident() -> None:
    sm = run([(1, 6, SEATED), (6, 16, ITEMS), (16, 22, SEATED), (22, 40, EMPTY)])

    (review,) = by_type(sm.events, "review_needed")
    assert review.dirty_since_ms is not None
    assert not by_type(sm.events, "cleaning_resolved")  # nothing resolves an ended incident
    assert sm.open_incident is None


def test_one_notification_per_outcome() -> None:
    table = TableConfig(table_id="T03", zone="center", seat_count=2,
                        table_outline=[[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]])  # fmt: skip
    sm = run([(1, 6, SEATED), (6, 16, ITEMS)])
    dismissed, state = sm.disable_dirty_status(16_000)
    actions = [event_to_live_notification(e, table, sm.state).action for e in (dismissed, state)]
    assert actions == ["monitoring_disabled", "monitoring_disabled"]  # deduped in the live loop
    assert "cleaned" not in actions


def test_live_run_writes_one_outcome_notification_and_a_manifest(tmp_path: Path) -> None:
    video = _write_synthetic_video(tmp_path / "live.mp4", seconds=32, fps=5)
    cfg = _make_config(str(video))

    from test_live_process_and_reference import _ScriptedDetectorWithReference  # type: ignore

    from delever_vision.reference_builder import build_reference_from_video

    ref = build_reference_from_video(cfg, _write_synthetic_video(tmp_path / "ref.mp4", 6, 5),
                                     source_mode="reference_video", max_samples=10)  # fmt: skip
    events_p = tmp_path / "events.jsonl"
    notes_p = tmp_path / "notifications.jsonl"
    manifest_p = tmp_path / "events.manifest.json"
    run_live_table_process(
        video_path=video,
        camera_config=cfg,
        detector=_ScriptedDetectorWithReference(ref.scorer),
        run_id="syn_v11_live",
        output_events_path=events_p,
        output_notifications_path=notes_p,
        output_manifest_path=manifest_p,
    )
    events = [json.loads(line) for line in events_p.read_text().splitlines() if line.strip()]
    notes = [json.loads(line) for line in notes_p.read_text().splitlines() if line.strip()]
    for event in events:
        assert set(event).issubset(DILSHOD_ALLOWED_KEYS)
        assert event["ts_ms"] % 200 == 0  # 5 fps frame grid: ts = frame * 1000 / 5
    resolved = [e for e in events if e["type"] == "cleaning_resolved"]
    assert len(resolved) == 1
    cleaned = [n for n in notes if n["action"] == "cleaned"]
    assert len(cleaned) == 1
    assert cleaned[0]["incident_id"] == resolved[0]["incident_id"]
    assert len([n for n in notes if n["action"] == "needs_cleaning"]) == 1

    manifest = json.loads(manifest_p.read_text())
    assert manifest["manifest_version"] == "1.1"
    assert manifest["run_id"] == "syn_v11_live"
    assert manifest["camera_id"] == "hall"
    assert manifest["recording"]["media_id"] == "live.mp4"
    assert len(manifest["recording"]["sha256"]) == 64
    assert manifest["recording"]["frame_count"] == 160
    assert manifest["recording"]["duration_ms"] == frame_index_ts_ms(159, 5.0)
    assert manifest["timeline"] == {"ts_convention": "frame_index", "offset_ms": 0,
                                    "sample_fps": 1.0}  # fmt: skip


def test_frame_index_timestamps() -> None:
    assert [frame_index_ts_ms(k, 30.0) for k in (0, 1, 2, 3, 5160)] == [0, 33, 67, 100, 172_000]


def test_manifest_lists_occupancy_only_tables(tmp_path: Path) -> None:
    video = tmp_path / "v.bin"
    video.write_bytes(np.zeros(16, dtype=np.uint8).tobytes())
    cfg = CameraConfig.model_validate(
        json.loads(Path("configs/clips/g421_1720_cafe_lobby.json").read_text())
    )
    manifest = build_run_manifest(
        run_id="r", camera_config=cfg, video_path=video, frames_decoded=9001, fps=30.0,
        width=1920, height=1072, detector_name="d",
    )  # fmt: skip
    assert manifest["camera_id"] == "G421"
    assert manifest["dirty_monitoring"]["disabled_tables"] == ["T06", "T07"]
    assert manifest["recording"]["duration_ms"] == 300_000
