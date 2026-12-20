"""Tests for 12 AM / quiet auto-reference extraction and live table monitoring process."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from delever_vision.config import (
    CameraConfig,
    Resolution,
    SeatZone,
    StateMachineConfig,
    TableConfig,
)
from delever_vision.detector import BaseTableDetector, Detection
from delever_vision.events import read_events_jsonl
from delever_vision.live_process import run_live_table_process
from delever_vision.reference_builder import build_reference_from_video
from delever_vision.state_machine import TableObservation


DILSHOD_ALLOWED_KEYS = frozenset(
    {
        "run_id",
        "event_id",
        "ts_ms",
        "camera_id",
        "type",
        "table_id",
        "state",
        "prev_state",
        "incident_id",
        "duration_ms",
        "confidence",
        "reason",
        "snapshot_path",
        # Contract 1.1 timing fields
        "arrival_ms",
        "departure_ms",
        "dirty_since_ms",
        "clear_since_ms",
    }
)


def _make_config(video_path: str = "") -> CameraConfig:
    return CameraConfig(
        camera_id="hall",
        clip_id="synthetic_live",
        video_path=video_path,
        resolution=Resolution(width=320, height=240),
        fps_hint=5.0,
        sample_fps=1.0,
        tables=[
            TableConfig(
                table_id="T01",
                zone="window",
                seat_count=4,
                table_outline=[[0.25, 0.30], [0.75, 0.30], [0.75, 0.70], [0.25, 0.70]],
                seat_zones=[
                    SeatZone(
                        seat_id="T01_S",
                        polygon=[[0.20, 0.20], [0.80, 0.20], [0.80, 0.80], [0.20, 0.80]],
                    )
                ],
            )
        ],
        thresholds=StateMachineConfig(
            occupied_enter_ms=3000,
            absence_grace_ms=4000,
            clear_confirm_ms=3000,
            cleaning_alert_delay_ms=8000,
            vote_window_size=2,
            items_enter_votes=2,
            items_exit_votes=0,
            seated_enter_votes=2,
            seated_exit_votes=0,
            unknown_enter_ms=1000,
            unknown_exit_ms=1000,
        ),
    )


def _write_synthetic_video(path: Path, seconds: int = 32, fps: int = 5) -> Path:
    """Create a small MP4:
    0..5s: empty clean wood tabletop
    6..11s: person seated
    12..24s: person gone, plate & cup left behind
    25..31s: waiter cleared dishes (clean wood tabletop again)
    """
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, float(fps), (320, 240))
    rng = np.random.default_rng(123)
    base = np.full((240, 320, 3), (45, 50, 55), dtype=np.uint8)
    # Textured wooden tabletop in center [80..240, 72..168]
    base[72:168, 80:240] = (90, 130, 165)
    for y in range(72, 168, 4):
        d = int(rng.integers(-6, 7))
        base[y : y + 4, 80:240] = np.clip(base[y : y + 4, 80:240].astype(np.int16) + d, 0, 255)

    for s in range(seconds):
        frame = base.copy()
        if 12 <= s <= 24:
            # Draw dark tray + white plate + coffee cup on tabletop
            cv2.rectangle(frame, (105, 88), (185, 150), (45, 40, 45), -1)
            cv2.circle(frame, (145, 118), 20, (240, 240, 240), -1)
            cv2.circle(frame, (205, 120), 12, (25, 25, 30), -1)
        for _ in range(fps):
            writer.write(frame)
    writer.release()
    return path


class _ScriptedDetectorWithReference(BaseTableDetector):
    """Uses ground-truth person schedule + real TabletopChangeScorer from 12 AM reference."""

    name = "scripted_with_ref"

    def __init__(self, scorer) -> None:
        self.scorer = scorer

    def detect_frame(
        self, frame: np.ndarray | None, ts_ms: int, camera_config: CameraConfig
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        sec = ts_ms / 1000.0
        seated = 6.0 <= sec <= 11.0
        t = camera_config.tables[0]
        items = False
        if not seated and frame is not None and self.scorer.has_reference(t.table_id):
            items = self.scorer.score_frame(t.table_id, frame, t.table_outline).items_detected
        return (
            {
                t.table_id: TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    confidence=0.95,
                    seated_person_present=seated,
                    person_in_table_area=seated,
                    items_present=items,
                )
            },
            [],
        )


def test_auto_reference_from_quiet_video_and_live_process_end_to_end(tmp_path: Path) -> None:
    # 1. Create a 12 AM quiet reference video (all clean wood tabletop, slight lighting shift)
    ref_vid = _write_synthetic_video(tmp_path / "midnight_12am.mp4", seconds=6, fps=5)
    live_vid = _write_synthetic_video(tmp_path / "lunch_live.mp4", seconds=32, fps=5)
    cfg = _make_config(str(live_vid))

    # Build automatic clean reference from the 12 AM video
    ref_dir = tmp_path / "refs"
    ref_res = build_reference_from_video(
        cfg,
        ref_vid,
        source_mode="reference_video",
        max_samples=10,
        top_k_median=5,
        save_dir=ref_dir,
    )
    assert ref_res.scorer.has_reference("T01")
    assert (ref_dir / "reference_manifest.json").exists()
    assert (ref_dir / "ref_hall_T01.jpg").exists()

    # 2. Run the live process end-to-end on the lunch video
    events_p = tmp_path / "events.jsonl"
    notif_p = tmp_path / "notifications.jsonl"
    live_state_p = tmp_path / "live_state.json"
    analytics_p = tmp_path / "analytics.json"
    out_vid_p = tmp_path / "annotated.mp4"

    streamed_actions: list[str] = []
    det = _ScriptedDetectorWithReference(ref_res.scorer)
    result = run_live_table_process(
        video_path=live_vid,
        camera_config=cfg,
        detector=det,
        run_id="live_test_1",
        output_events_path=events_p,
        output_notifications_path=notif_p,
        output_live_state_path=live_state_p,
        output_video_path=out_vid_p,
        output_analytics_path=analytics_p,
        on_notification=lambda n: streamed_actions.append(n.action),
    )

    # 3. Verify strict Dilshod-contract compliance (zero unknown keys)
    raw_lines = [l for l in events_p.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(raw_lines) == len(result.events)
    for line in raw_lines:
        obj = json.loads(line)
        assert set(obj.keys()).issubset(DILSHOD_ALLOWED_KEYS)
        assert "schema_version" not in obj and "source" not in obj

    parsed = read_events_jsonl(events_p)
    assert any(e.type == "cleaning_opened" for e in parsed)
    assert any(e.type == "cleaning_resolved" for e in parsed)

    # 4. Verify live site notifications follow exact occupied -> emptied_dirty -> needs_cleaning -> cleaned lifecycle
    assert "occupied" in streamed_actions
    assert "emptied_dirty" in streamed_actions
    assert "needs_cleaning" in streamed_actions
    assert "cleaned" in streamed_actions
    # Contract 1.1: exactly one "cleaned" and one "needs_cleaning" for the one incident.
    assert streamed_actions.count("cleaned") == 1
    assert streamed_actions.count("needs_cleaning") == 1

    # 5. Verify live_state.json, annotated.mp4, and offline analytics.json all exist & parse cleanly
    live_state = json.loads(live_state_p.read_text(encoding="utf-8"))
    assert live_state["tables"][0]["table_id"] == "T01"
    assert live_state["tables"][0]["state"] == "clear"
    assert live_state["open_cleaning_alerts"] == []
    assert out_vid_p.exists() and out_vid_p.stat().st_size > 0
    assert analytics_p.exists()
    assert result.analytics is not None
    assert result.analytics.tables[0].incidents_opened == 1
    assert result.analytics.tables[0].incidents_resolved == 1


def test_disable_dirty_detection_config_and_runtime_override() -> None:
    from delever_vision.events import TableState
    from delever_vision.state_machine import TableStateMachine

    # 1. Config-disabled dirty detection: departure with items transitions directly to clear
    cfg_off = StateMachineConfig(
        enable_dirty_detection=False,
        occupied_enter_ms=2000,
        absence_grace_ms=3000,
        vote_window_size=2,
        seated_enter_votes=2,
        seated_exit_votes=0,
        items_enter_votes=2,
        items_exit_votes=0,
    )
    sm_off = TableStateMachine("r1", "cam1", "T06", config=cfg_off, initial_state=TableState.OCCUPIED)
    for sec in range(1, 10):
        sm_off.update(
            TableObservation(
                ts_ms=sec * 1000,
                frame_ok=True,
                confidence=0.95,
                seated_person_present=False,
                items_present=True,
            )
        )
    assert sm_off.state == TableState.CLEAR
    assert not any(e.state == TableState.DIRTY for e in sm_off.events)
    assert not any(e.type == "cleaning_opened" for e in sm_off.events)

    # 2. Runtime system override: active dirty incident cleanly resolves and disables future dirty
    cfg_on = StateMachineConfig(
        enable_dirty_detection=True,
        occupied_enter_ms=2000,
        absence_grace_ms=3000,
        cleaning_alert_delay_ms=5000,
        vote_window_size=2,
        seated_enter_votes=2,
        seated_exit_votes=0,
        items_enter_votes=2,
        items_exit_votes=0,
    )
    sm_on = TableStateMachine("r1", "cam1", "T05", config=cfg_on, initial_state=TableState.OCCUPIED)
    for sec in range(1, 9):
        sm_on.update(
            TableObservation(
                ts_ms=sec * 1000,
                frame_ok=True,
                confidence=0.90,
                seated_person_present=False,
                items_present=True,
            )
        )
    assert sm_on.state == TableState.DIRTY
    assert sm_on.open_incident is not None

    emitted = sm_on.disable_dirty_status(10_000)
    # Contract 1.1: switching monitoring off dismisses the incident; it is never a cleaning.
    assert not any(e.type == "cleaning_resolved" for e in emitted)
    dismissed = [e for e in emitted if e.type == "cleaning_dismissed"]
    assert len(dismissed) == 1
    assert dismissed[0].reason == "dirty_monitoring_disabled"
    assert sm_on.state == TableState.CLEAR
    assert sm_on.open_incident is None
    assert sm_on.cfg.enable_dirty_detection is False


def test_clear_to_dirty_strict_guard_and_post_clear_cooldown() -> None:
    from delever_vision.events import TableState
    from delever_vision.state_machine import TableStateMachine

    cfg = StateMachineConfig(
        clear_to_dirty_confirm_ms=10_000,
        clear_to_dirty_min_confidence=0.70,
        clear_confirm_ms=4_000,
        post_clear_cooldown_ms=15_000,
        vote_window_size=2,
        items_enter_votes=2,
        items_exit_votes=0,
    )
    sm = TableStateMachine("r2", "cam1", "T05", config=cfg, initial_state=TableState.CLEAR)

    # Low-confidence (0.60 < 0.70) items on an empty table must NOT flip CLEAR -> DIRTY
    for sec in range(1, 16):
        sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.60, items_present=True))
    assert sm.state == TableState.CLEAR

    # High-confidence (0.85) sustained for 10s DOES flip CLEAR -> DIRTY
    for sec in range(16, 30):
        sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.85, items_present=True))
    assert sm.state == TableState.DIRTY

    # Continuous watching: cleared surface for 4s automatically resolves DIRTY -> CLEAR
    for sec in range(30, 38):
        sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.90, items_present=False))
    assert sm.state == TableState.CLEAR

    # Immediate post-clear flicker during 15s cooldown must NOT bounce back to DIRTY
    for sec in range(38, 49):
        sm.update(TableObservation(ts_ms=sec * 1000, confidence=0.90, items_present=True))
    assert sm.state == TableState.CLEAR


def test_clean_reference_gate_suppresses_permanent_fixture_false_positives() -> None:
    from delever_vision.detector import COCO_DISH_CLASSES, CocoYoloTableDetector, Detection
    from delever_vision.tabletop_change import TabletopChangeScorer

    # Build a synthetic clean wooden tabletop with a permanent napkin caddy
    clean_frame = np.full((240, 320, 3), (50, 55, 60), dtype=np.uint8)
    clean_frame[72:168, 80:240] = (95, 130, 165)
    cv2.rectangle(clean_frame, (205, 95), (225, 125), (170, 140, 195), -1)  # permanent pink caddy

    outline = [(0.25, 0.30), (0.75, 0.30), (0.75, 0.70), (0.25, 0.70)]
    table = TableConfig(table_id="T05", zone="window", seat_count=2, table_outline=outline)

    scorer = TabletopChangeScorer(change_threshold=0.34)
    scorer.register_reference_frame("T05", clean_frame, outline)

    # Create detector instance without loading weights (test _observe_table directly)
    det = CocoYoloTableDetector.__new__(CocoYoloTableDetector)
    det.change_scorer = scorer
    det.reference_gate_min_change = 0.16
    det._tableware_model = None
    det.tableware_conf = 0.45
    det.tableware_imgsz = 320
    det.device = None

    # Bogus COCO "cup" detected on the unchanged permanent caddy -> suppressed by clean reference gate!
    fake_caddy_dish = [
        Detection(label="cup", class_id=next(iter(COCO_DISH_CLASSES)), confidence=0.65, box_norm=(0.64, 0.40, 0.70, 0.52))
    ]
    obs_clean = det._observe_table(table, 1000, people=[], dishes=fake_caddy_dish, frame_quality=1.0, frame=clean_frame)
    assert obs_clean.items_present is False

    # Now place a real white plate + dark mug on the tabletop -> detected with high confidence!
    dirty_frame = clean_frame.copy()
    cv2.circle(dirty_frame, (140, 120), 22, (245, 245, 245), -1)
    cv2.circle(dirty_frame, (185, 130), 12, (20, 20, 25), -1)
    obs_dirty = det._observe_table(table, 2000, people=[], dishes=fake_caddy_dish, frame_quality=1.0, frame=dirty_frame)
    assert obs_dirty.items_present is True
    assert obs_dirty.confidence >= 0.60
