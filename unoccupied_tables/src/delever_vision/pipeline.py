"""End-to-end video pipeline: OpenCV video timestamps -> detector -> state machine -> JSONL."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import cv2

from delever_vision.config import CameraConfig
from delever_vision.detector import BaseTableDetector
from delever_vision.events import TableEvent, TableState, write_events_jsonl
from delever_vision.geometry import crop_tabletop
from delever_vision.state_machine import TableStateMachine


@dataclass
class PipelineStats:
    run_id: str
    camera_id: str
    clip_id: str
    detector_name: str
    frames_processed: int
    video_duration_ms: int
    wall_time_s: float
    effective_fps: float
    mean_infer_ms: float
    event_count: int
    unknown_ms_by_table: dict[str, int]
    final_state_by_table: dict[str, str]


def run_video_pipeline(
    video_path: str | Path,
    camera_config: CameraConfig,
    detector: BaseTableDetector,
    *,
    run_id: str,
    output_events_path: str | Path | None = None,
    snapshots_dir: str | Path | None = None,
    max_seconds: float | None = None,
) -> tuple[list[TableEvent], PipelineStats]:
    """Replay a recorded clip at `camera_config.sample_fps` and emit JSONL table events."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise FileNotFoundError(f"Could not open video: {video_path}")

    native_fps = float(cap.get(cv2.CAP_PROP_FPS) or camera_config.fps_hint or 30.0)
    if native_fps <= 0.0:
        native_fps = camera_config.fps_hint
    sample_interval_ms = int(round(1000.0 / camera_config.sample_fps))
    step_frames = max(1, int(round(native_fps / camera_config.sample_fps)))

    machines: dict[str, TableStateMachine] = {
        t.table_id: TableStateMachine(
            run_id=run_id,
            camera_id=camera_config.camera_id,
            table_id=t.table_id,
            config=camera_config.thresholds,
            initial_state=TableState.UNKNOWN,
        )
        for t in camera_config.tables
        if not t.excluded
    }
    table_lookup = {t.table_id: t for t in camera_config.tables}

    snap_root = Path(snapshots_dir) if snapshots_dir else None
    if snap_root is not None:
        snap_root.mkdir(parents=True, exist_ok=True)

    all_events: list[TableEvent] = []
    infer_times_ms: list[float] = []
    frames_processed = 0
    last_ts_ms = 0
    frame_idx = 0

    wall_start = time.perf_counter()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_idx % step_frames != 0:
                frame_idx += 1
                continue

            pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            ts_ms = int(round(pos_ms)) if pos_ms and pos_ms > 0 else int(
                round((frame_idx / native_fps) * 1000.0)
            )
            if frames_processed > 0 and ts_ms <= last_ts_ms:
                ts_ms = last_ts_ms + sample_interval_ms
            last_ts_ms = ts_ms

            if max_seconds is not None and ts_ms > int(max_seconds * 1000):
                break

            t0 = time.perf_counter()
            observations, _ = detector.detect_frame(frame, ts_ms, camera_config)
            infer_times_ms.append((time.perf_counter() - t0) * 1000.0)

            for table_id, sm in machines.items():
                obs = observations[table_id]
                new_events = sm.update(obs)
                for ev in new_events:
                    if snap_root is not None and ev.type in {
                        "cleaning_opened",
                        "cleaning_resolved",
                        "review_needed",
                    }:
                        crop = crop_tabletop(frame, table_lookup[table_id].table_outline)
                        if crop.size > 0:
                            snap_name = f"{run_id}_{camera_config.camera_id}_{table_id}_{ev.ts_ms}_{ev.type}.jpg"
                            snap_path = snap_root / snap_name
                            cv2.imwrite(str(snap_path), crop)
                            ev.snapshot_path = str(snap_path.as_posix())
                    all_events.append(ev)

            frames_processed += 1
            frame_idx += 1
    finally:
        cap.release()

    wall_time = max(1e-6, time.perf_counter() - wall_start)
    all_events.sort(key=lambda e: (e.ts_ms, e.table_id, e.event_id))

    if output_events_path is not None:
        write_events_jsonl(all_events, output_events_path)

    stats = PipelineStats(
        run_id=run_id,
        camera_id=camera_config.camera_id,
        clip_id=camera_config.clip_id,
        detector_name=detector.name,
        frames_processed=frames_processed,
        video_duration_ms=last_ts_ms,
        wall_time_s=round(wall_time, 3),
        effective_fps=round(frames_processed / wall_time, 2),
        mean_infer_ms=round(
            sum(infer_times_ms) / max(1, len(infer_times_ms)), 2
        ),
        event_count=len(all_events),
        unknown_ms_by_table={tid: sm.unknown_total_ms for tid, sm in machines.items()},
        final_state_by_table={tid: sm.state.value for tid, sm in machines.items()},
    )
    return all_events, stats
